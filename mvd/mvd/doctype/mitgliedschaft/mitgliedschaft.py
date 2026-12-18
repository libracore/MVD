# -*- coding: utf-8 -*-
# Copyright (c) 2021-2024, libracore and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import json
import datetime
import requests
from PyPDF2 import PdfFileWriter
import re
import frappe
from mvd.mvd.utils.web_login import get_web_login_user
from mvd.mvd.utils.rechnungs_bankkonto import get_rechnungs_bankkonto
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint
from frappe.utils.data import add_days, getdate, now, today
from frappe.utils.pdf import get_file_data_from_writer
from mvd.mvd.service_plattform.request_worker import mvm_neuanlage, mvm_update
from mvd.mvd.utils.qrr_reference import get_qrr_reference
from mvd.mvd.utils.manuelle_rechnungs_items import get_mitgliedschafts_artikel_geschaeft
from mvd.mvd.doctype.fakultative_rechnung.fakultative_rechnung import create_hv_fr
from mvd.mvd.doctype.druckvorlage.druckvorlage import get_druckvorlagen, replace_mv_keywords
from mvd.mvd.doctype.mitglied_main_naming.mitglied_main_naming import create_new_id, create_new_number
from mvd.mvd.doctype.arbeits_backlog.arbeits_backlog import close_open_validations
from mvd.mvd.doctype.mitgliedschaft.utils import get_anredekonvention, get_adressblock, get_rg_adressblock, \
                                                get_naechstes_jahr_geschuldet, mahnstopp, create_korrespondenz, \
                                                sp_updater, get_sektion_code, create_web_login_user
from mvd.mvd.doctype.mitgliedschaft.kontakt_handling import create_kontakt, update_kontakt
from mvd.mvd.doctype.mitgliedschaft.finance_utils import set_max_reminder_level, check_folgejahr_regelung, kuendigung_rechnungen_abbrechen
from mvd.mvd.doctype.mitgliedschaft.process_utils.update_zahlungsdaten import get_ampelfarbe
from frappe.utils.background_jobs import enqueue
from mvd.mvd.utils import is_job_already_running, rg_massenlauf_log
from mvd.mvd.utils.nextcloud import handle_mitgliedschafts_folder

class Mitgliedschaft(Document):
    def set_new_name(self):
        if not self.mitglied_id:
            # check ob neue ID inkl. oder exkl. neuer Nummer
            if self.status_c in ('Interessent*in', 'Zuzug'):
                new_nr = False
            else:
                new_nr = True
            
            # check ob nur neue ID zu bestehender Nummer
            if self.status_c == 'Zuzug':
                existing_nr = self.mitglied_nr
            else:
                existing_nr = False
            
            mitglied_nummer_obj = create_new_id(new_nr=new_nr, existing_nr=existing_nr, mitglied_hash=self.mitglied_hash or None)
            if mitglied_nummer_obj:
                self.mitglied_id = mitglied_nummer_obj["id"]
                self.mitglied_hash = mitglied_nummer_obj["mitglied_hash"]
                if not self.mitglied_nr or self.mitglied_nr == 'MV':
                    if mitglied_nummer_obj["nr"]:
                        self.mitglied_nr = mitglied_nummer_obj["nr"]
                    else:
                        self.mitglied_nr = 'MV'
            else:
                frappe.throw("Die gewünschte Mitgliedschaft konnte nicht erstellt werden.")
        else:
            if not self.mitglied_hash:
                mitglied_main_naming = frappe.db.sql("""
                                                    SELECT `mitglied_hash`
                                                    FROM `tabMitglied Main Naming`
                                                    WHERE `mitglied_id` = {0}
                                                    LIMIT 1
                                                    """.format(self.mitglied_id), as_dict=True)
                if len(mitglied_main_naming) > 0:
                    mitglied_main_naming = mitglied_main_naming[0].mitglied_hash
                else:
                    mitglied_main_naming = False
                
                if mitglied_main_naming:
                    self.mitglied_hash = mitglied_main_naming
                else:
                    frappe.log_error("Mitglied: {0}".format(self.mitglied_id), 'Missing Mitglied-Hash')

        return

    def after_insert(self):
        # Anlage NextCloud Mitgliedschafts- oder Interessenten-Ordner
        handle_mitgliedschafts_folder(self)
    
    def validate(self):
        # Hotfix ISS-2024-60 / #942
        zuzugsdatum = None
        if self.zuzug:
            zuzugsdatum = self.zuzug
        
        if not self.flags.from_import:
            # Update max Reminder Level
            set_max_reminder_level(self)
            
            # ampelfarbe
            get_ampelfarbe(self)
            
            # Prüfe Jahr Bezahlt (Mitgliedschaft & HV) bezgl. Folgejahr Regelung
            if self.status_c != 'Inaktiv':
                check_folgejahr_regelung(self)
            
            # Deaktivieren des Web-Logins #1643
            if self.status_c in ['Inaktiv', 'Ausschluss']:
                disable_web_login(self.mitglied_nr)

        if cint(self.validierung_notwendig) != 1:
            # entferne Telefonnummern mit vergessenen Leerschlägen
            self.remove_unnecessary_blanks()

            # entferne Telefonnummern Duplikate
            self.remove_unnecessary_numbers()
            
            # handling von Kontakt(en), Adresse(n) und Kunde(n)
            self.handling_kontakt_adresse_kunde()
            
            # entferne "Postfach" aus Strasse falls vorhanden
            if cint(self.postfach) == 1 and self.strasse == 'Postfach':
                self.strasse = ''
            
            # Briefanrede
            self.briefanrede = get_anredekonvention(self=self)
            
            # Rechnungs Briefanrede
            self.rg_briefanrede = get_anredekonvention(self=self, rg=True)
            
            # Adressblock
            self.adressblock = get_adressblock(self)
            
            # Rechnungs Adressblock
            self.rg_adressblock = get_rg_adressblock(self)
            
            if not self.flags.from_import:
                # preisregel
                self.check_preisregel()
                
                # prüfen und setzen des Wertes naechstes_jahr_geschuldet
                self.naechstes_jahr_geschuldet = cint(get_naechstes_jahr_geschuldet(self.name, live_data=self))
            
            # Hotfix Zuzugs-Korrespondenz
            if self.zuzug_von:
                # mit Massenlauf-Vormerkung
                if self.zuzug_massendruck:
                    if cint(self.zuzug_massendruck) == 1:
                        if not self.zuzugs_rechnung and not self.zuzug_korrespondenz:
                            if self.kunde_mitglied:
                                self.zuzug_massenlauf_korrespondenz()
                                self.zuzug_durch_sp = 0
                # ohne Massenlauf-Vormerkung
                elif self.zuzug_durch_sp:
                    if cint(self.zuzug_durch_sp) == 1:
                        if self.kunde_mitglied:
                            self.zuzug_massenlauf_korrespondenz()
                            self.zuzug_durch_sp = 0
            
            # setze CB "Aktive Mitgliedschaft"
            if self.status_c not in ('Gestorben', 'Wegzug', 'Ausschluss', 'Inaktiv'):
                self.aktive_mitgliedschaft = 1
            else:
                self.aktive_mitgliedschaft = 0
            
            if not self.flags.from_import:
                # schliesse offene abreits backlogs
                close_open_validations(self.name, 'Daten Validieren')
                if not cint(self.interessent_innenbrief_mit_ez) == 1:
                    close_open_validations(self.name, 'Interessent*Innenbrief mit EZ')
                if not cint(self.anmeldung_mit_ez) == 1:
                    close_open_validations(self.name, 'Anmeldung mit EZ')
                
                # beziehe mitglied_nr wenn umwandlung von Interessent*in
                if self.status_c not in ('Interessent*in', 'Inaktiv') and self.mitglied_nr == 'MV':
                    self.mitglied_nr = create_new_number(id=self.name)['nr']
                    self.letzte_bearbeitung_von = 'User'
            
            # hotfix für onlineHaftpflicht value (null vs 0)
            if not self.online_haftpflicht:
                self.online_haftpflicht = '0'
            
            # Regions-Zuordnung anhand PLZ
            if not cint(self.region_manuell) == 1:
                self.region = self.get_region()
        
            # Mahnstopp in Rechnungen setzen
            if self.status_c in ('Gestorben', 'Ausschluss'):
                self.mahnstopp = '2099-12-31'
            
            if self.mahnstopp:
                mahnstopp(self.name, self.mahnstopp)
            
            # Anzahl M+W Update anhand Retouren in Folge
            if self.retoure_in_folge and self.m_und_w > 0:
                self.m_und_w = 0
            
            # halte ggf. Faktura Kunde synchron
            self.check_faktura_kunde()
            
            # Hotfix ISS-2024-60 / #942
            if not self.zuzug and zuzugsdatum:
                self.zuzug = zuzugsdatum
            
            # Hotfix #998
            if self.language not in ['de', 'fr', 'it']:
                self.language = 'de'

            # sende neuanlage/update an sp wenn letzter bearbeiter nich SP
            if not self.asloca_id and not (self.status_c == 'Interessent*in' and self.mvs_quelle):
                sp_updater(self)
        
        # Hotfix ISS-2024-60 / #942
        if not self.zuzug and zuzugsdatum:
            self.zuzug = zuzugsdatum
        
        if self.mitglied_nr != "MV" and not self.flags.from_addresschange:
            # #1179
            from mvd.mvd.doctype.digitalrechnung.digitalrechnung import digitalrechnung_mapper
            mitglied_hash = digitalrechnung_mapper(mitglied=self)
            if self.mitglied_hash != mitglied_hash:
                frappe.log_error("Mitglied: {0}\nDigitalrechnung: {1}".format(self.mitglied_hash, mitglied_hash), 'Unmatching Mitglied-Hash')

            # #1259
            if not self.flags.from_import:
                reactivate_web_login(self)
            if cint(self.web_login_user_created) != 1:
                create_web_login_user(self.mitglied_nr)
                self.web_login_user_created = 1
        
        # Lösche alle Einträge wenn das Solidarmitglied entfernt wird
        if not self.hat_solidarmitglied:
            self.anrede_2 = None
            self.nachname_2 = None
            self.vorname_2 = None
            self.tel_p_2 = None
            self.tel_m_2 = None
            self.tel_g_2 = None
            self.e_mail_2 = None
        
        # Automatische Formatierung von allen Telefonnummern
        phone_fields = [
        "tel_p_1", "tel_m_1", "tel_g_1", 
        "tel_p_2", "tel_m_2", "tel_g_2", 
        "rg_tel_p", "rg_tel_m", "rg_tel_g"
        ]
        for phone_number in phone_fields:
            val = self.get(phone_number)
            if val:
                formatted = format_phone_number(val)
                self.set(phone_number, formatted)
        
        # Prüfung ob Adressew geändert -> Addresschange #1556
        adress_changed =  self.check_for_address_change()

        # Objektadresse mit Korrespondenzadresse synchron halten wenn keine abweichende Objektadresse (#1671)
        if cint(self.abweichende_objektadresse) != 1:
            self.copy_korrespondenz_to_objektadresse()
        
        if adress_changed and not self.adressvalidierung_manuell:
            # Adressvalidierung -> diese kann abgestellt werden um die Validierung der Mitgliedschaft zu beschleunigen
            self.adressvalidierung_bestanden = 0
            self.adr_egaid = None
            res = validate_address(doc_type="Mitgliedschaft", doc=self)
            if not res.get("success"):
                frappe.msgprint(
                    msg="Die Adresse konnte nicht im amtlichen Gebäudeverzeichnis gefunden werden. Bitte Adresse auf korrekte Schreibweise überprüfen. <br>Hinweis: Es kann sein, dass eine korrekte Adresse nicht im Gebäudeverzeichnis enthalten ist. <br> Bei einem nicht bestandenen Adressabgleich wird der Prozess jedoch nicht unterbrochen. Das heisst, die Adresse wird trotzdem geändert oder die Mitgliedschaft wird trotzdem erstellt.",
                    title="Adressabgleich fehlgeschlagen",
                    indicator="orange"
                )
        
        if self.mitglied_nr != "MV":
            if frappe.db.exists("SP Mitglied Data", self.mitglied_nr):
                frappe.db.set_value("SP Mitglied Data", self.mitglied_nr, "needs_update", 1)
            else:
                from mvd.mvd.doctype.mitgliedschaft.utils import prepare_mvm_for_sp
                data = prepare_mvm_for_sp(self)
                new_spmd = frappe.get_doc({
                    'doctype': 'SP Mitglied Data',
                    'mitglied_nr': self.mitglied_nr,
                    'json': json.dumps(data, indent=2),
                    'needs_update': 0
                })
                new_spmd.insert(ignore_permissions=True)

        # prüfe offene Rechnungen bei sektionswechsel
        if self.status_c == 'Wegzug':
            if not is_job_already_running("Cancel SINV / FAK ({0})".format(self.mitglied_nr)):
                args = {
                        'mitgliedschaft': self.name
                    }
                enqueue("mvd.mvd.doctype.mitgliedschaft.finance_utils.cancel_sinv_fak_sektionswechsel", queue='short', job_name="Cancel SINV / FAK ({0})".format(self.mitglied_nr), timeout=2500, **args)
    
    def email_validierung(self, check=False):
        regex = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
        email_felder = ['e_mail_1', 'e_mail_2', 'rg_e_mail']
        failed_mails = []
        for email_feld in email_felder:
            email = self.get(email_feld)
            if email:
                if(re.fullmatch(regex, email)):
                    # all good
                    pass
                else:
                    if not check:
                        self.add_comment('Comment', text='Die E-Mail-Adresse {0} musste entfernt werden, da sie als ungültig erkannt wurde.'.format(email))
                        self.set(email_feld, None)
                    else:
                        failed_mails.append(email)
        if len(failed_mails) > 0:
            return ", ".join(failed_mails)
        else:
            return 1
    
    def remove_unnecessary_blanks(self):
        # Hauptmitglied
        if self.tel_p_1:
            if not len(self.tel_p_1.replace(" ", "")) > 0:
                self.tel_p_1 = None
        if self.tel_m_1:
            if not len(self.tel_m_1.replace(" ", "")) > 0:
                self.tel_m_1 = None
        if self.tel_g_1:
            if not len(self.tel_g_1.replace(" ", "")) > 0:
                self.tel_g_1 = None
        
        # Solidarmitglied
        if self.tel_p_2:
            if not len(self.tel_p_2.replace(" ", "")) > 0:
                self.tel_p_2 = None
        if self.tel_m_2:
            if not len(self.tel_m_2.replace(" ", "")) > 0:
                self.tel_m_2 = None
        if self.tel_g_2:
            if not len(self.tel_g_2.replace(" ", "")) > 0:
                self.tel_g_2 = None
        
        # Rechnungskontakt
        if self.rg_tel_p:
            if not len(self.rg_tel_p.replace(" ", "")) > 0:
                self.rg_tel_p = None
        if self.rg_tel_m:
            if not len(self.rg_tel_m.replace(" ", "")) > 0:
                self.rg_tel_m = None
        if self.rg_tel_g:
            if not len(self.rg_tel_g.replace(" ", "")) > 0:
                self.rg_tel_g = None
    
    def get_region(self):
        plz = ''.join(filter(str.isdigit, self.plz)) # remove characters except digits (e.g.: 'D-12345' -> '12345')
        
        if len(plz) < 1:
            return None
        
        region = frappe.db.sql("""SELECT
                                    `parent`
                                FROM `tabRegion PLZ`
                                WHERE `plz_von` <= {plz}
                                AND `plz_bis` >= {plz}
                                AND `parent` IN (
                                    SELECT
                                        `name`
                                    FROM `tabRegion`
                                    WHERE `sektion_id` = '{sektion}'
                                ) LIMIT 1""".format(plz=plz, sektion=self.sektion_id), as_dict=True)
        if len(region) > 0:
            return region[0].parent
        else:
            return None

    def zuzug_massenlauf_korrespondenz(self):
        # erstelle ggf. neue Rechnung
        mit_rechnung = False
        if self.bezahltes_mitgliedschaftsjahr < cint(now().split("-")[0]):
            if self.naechstes_jahr_geschuldet == 1:
                mit_rechnung = create_mitgliedschaftsrechnung(self.name, mitgliedschaft_obj=self, jahr=cint(now().split("-")[0]), submit=True, attach_as_pdf=True, druckvorlage=get_druckvorlagen(sektion=self.sektion_id, dokument='Zuzug mit EZ', mitgliedtyp=self.mitgliedtyp_c, reduzierte_mitgliedschaft=self.reduzierte_mitgliedschaft, language=self.language)['default_druckvorlage'])
        
        
        if mit_rechnung:
            self.zuzugs_rechnung = mit_rechnung
        else:
            druckvorlage = frappe.get_doc("Druckvorlage", get_druckvorlagen(sektion=self.sektion_id, dokument='Zuzug ohne EZ', mitgliedtyp=self.mitgliedtyp_c, reduzierte_mitgliedschaft=self.reduzierte_mitgliedschaft, language=self.language)['default_druckvorlage'])
            _new_korrespondenz = frappe.copy_doc(druckvorlage)
            _new_korrespondenz.doctype = 'Korrespondenz'
            _new_korrespondenz.sektion_id = self.sektion_id
            _new_korrespondenz.titel = 'Zuzug ohne EZ'
            
            new_korrespondenz = frappe._dict(_new_korrespondenz.as_dict())
            keys_to_remove = [
                'mitgliedtyp_c',
                'validierungsstring',
                'language',
                'reduzierte_mitgliedschaft',
                'dokument',
                'default',
                'deaktiviert',
                'seite_1_qrr',
                'seite_1_qrr_spende_hv',
                'seite_2_qrr',
                'seite_2_qrr_spende_hv',
                'seite_3_qrr',
                'seite_3_qrr_spende_hv',
                'blatt_2_info_mahnung',
                'tipps_mahnung'
            ]
            for key in keys_to_remove:
                try:
                    new_korrespondenz.pop(key)
                except:
                    pass
            
            new_korrespondenz['mv_mitgliedschaft'] = self.mitglied_id
            new_korrespondenz['massenlauf'] = 0
            
            new_korrespondenz = frappe.get_doc(new_korrespondenz)
            new_korrespondenz.insert(ignore_permissions=True)
            frappe.db.commit()
            
            self.zuzug_korrespondenz =  new_korrespondenz.name
    
    def handling_kontakt_adresse_kunde(self):
        # Fix für Ticket #1442
        if self.postfach == 1 and not self.abweichende_objektadresse == 1:
            self.ensure_objekt_adresse()

        # Mitglied
        self.kunde_mitglied = self.validate_kunde_mitglied()
        self.kontakt_mitglied = self.validate_kontakt_mitglied(primary=True)
        self.adresse_mitglied, self.objekt_adresse = self.validate_adresse_mitglied()
        join_mitglied_contact_and_address(self.kontakt_mitglied, self.adresse_mitglied)

        # Solidarmitglied
        self.kontakt_solidarmitglied = self.validate_kontakt_mitglied(primary=False)
        if self.kontakt_solidarmitglied:
            if self.objekt_adresse:
                join_mitglied_contact_and_address(self.kontakt_solidarmitglied, self.objekt_adresse)
            else:
                join_mitglied_contact_and_address(self.kontakt_solidarmitglied, self.adresse_mitglied)
        
        # Rechnungsempfaenger
        if self.abweichende_rechnungsadresse:
            if self.unabhaengiger_debitor:
                self.rg_kunde = self.validate_rg_kunde()
                self.rg_kontakt = self.validate_rg_kontakt()
            else:
                self.rg_kunde = ''
                self.rg_kontakt = ''
            self.rg_adresse = self.validate_rg_adresse()
        else:
            self.rg_kunde = ''
            self.rg_kontakt = ''
            self.rg_adresse = ''
    
    def ensure_objekt_adresse(self):
        '''
            Sollte eine Mitgliedschaftsadresse ein Postfach besitzen,
            die Mitgliedschaft aber keine Objektadresse, so wird mit dieser Methode
            eine Objektadresse anhand der Mitgliedschaftsadresse angelegt.
        '''
        self.abweichende_objektadresse = 1
        self.objekt_zusatz_adresse = self.zusatz_adresse
        self.objekt_strasse = self.strasse
        self.objekt_hausnummer = self.nummer
        self.objekt_nummer_zu = self.nummer_zu
        self.objekt_plz = self.plz
        self.objekt_ort = self.ort
    
    def check_preisregel(self):
        if cint(self.reduzierte_mitgliedschaft) == 1:
            if not self.existing_preisregel():
                self.erstelle_preisregel()
            else:
                self.update_preisregel()
        else:
            if self.existing_preisregel():
                self.deaktiviere_preisregel()
    
    def existing_preisregel(self):
        qty = frappe.db.sql("""SELECT COUNT(`name`) AS `qty` FROM `tabPricing Rule`
                                WHERE `name` = 'Reduzierung {mitglied_id}'""".format(mitglied_id=str(self.mitglied_id)), as_dict=True)[0].qty
        if cint(qty) > 0:
            return True
        else:
            return False
    
    def deaktiviere_preisregel(self):
        customer = self.rg_kunde if self.rg_kunde else self.kunde_mitglied
        _pr = frappe.db.sql("""SELECT `name` FROM `tabPricing Rule`
                                WHERE `name` = 'Reduzierung {mitglied_id}'""".format(mitglied_id=str(self.mitglied_id)), as_dict=True)
        if len(_pr) > 0:
            pr = frappe.get_doc("Pricing Rule", _pr[0].name)
            pr.disable = 1
            pr.save(ignore_permissions=True)
            return
        else:
            return
    
    def erstelle_preisregel(self):
        customer = self.rg_kunde if self.rg_kunde else self.kunde_mitglied
        sektion = frappe.get_doc("Sektion", self.sektion_id)
        new_pr = frappe.get_doc({
            'doctype': 'Pricing Rule',
            'title': 'Reduzierung ' + str(self.mitglied_id),
            'selling': 1,
            'applicable_for': 'Customer',
            'customer': customer,
            'valid_from': '',
            'valid_upto': self.reduzierung_bis,
            'rate_or_discount': 'Rate',
            'rate': self.reduzierter_betrag,
            'items': [
                {
                    'item_code': sektion.mitgliedschafts_artikel if self.mitgliedtyp_c == 'Privat' else get_mitgliedschafts_artikel_geschaeft(sektion, self.mvb_typ)
                }
            ]
        })
        
        new_pr.insert(ignore_permissions=True)
        frappe.db.commit()
        return
    
    def update_preisregel(self):
        customer = self.rg_kunde if self.rg_kunde else self.kunde_mitglied
        sektion = frappe.get_doc("Sektion", self.sektion_id)
        _pr = frappe.db.sql("""SELECT `name` FROM `tabPricing Rule`
                                WHERE `name` = 'Reduzierung {mitglied_id}'""".format(mitglied_id=str(self.mitglied_id)), as_dict=True)
        if len(_pr) > 0:
            pr = frappe.get_doc("Pricing Rule", _pr[0].name)
            pr.disable = 0
            pr.customer = customer
            pr.valid_upto = self.reduzierung_bis
            pr.rate = self.reduzierter_betrag
            pr.items[0].item_code = sektion.mitgliedschafts_artikel if self.mitgliedtyp_c == 'Privat' else get_mitgliedschafts_artikel_geschaeft(sektion, self.mvb_typ)
            pr.save(ignore_permissions=True)
            return
        else:
            return
    
    def validate_rg_kunde(self):
        if self.rg_kunde:
            update_rg_kunde(self)
            return self.rg_kunde
        else:
            customer = create_rg_kunde(self)
            return customer
    
    def validate_rg_kontakt(self):
        if self.rg_kontakt:
            update_rg_kontakt(self)
            return self.rg_kontakt
        else:
            contact = create_rg_kontakt(self)
            return contact
    
    def validate_rg_adresse(self):
        if self.rg_adresse:
            rg_adresse = update_rg_adresse(self)
            return rg_adresse
        else:
            address = create_rg_adresse(self)
            return address

    def validate_kunde_mitglied(self):
        if self.kunde_mitglied:
            update_kunde_mitglied(self)
            return self.kunde_mitglied
        else:
            customer = create_kunde_mitglied(self)
            return customer
    
    def validate_kontakt_mitglied(self, primary):
        if primary:
            if self.kontakt_mitglied and self.kontakt_mitglied not in ['', 'None']:
                return update_kontakt(self, primary)
            else:
                return create_kontakt(self, primary)
        else:
            if self.kontakt_solidarmitglied and self.kontakt_solidarmitglied not in ['', 'None']:
                return update_kontakt(self, primary)
            else:
                if cint(self.hat_solidarmitglied) == 1:
                    return create_kontakt(self, primary)
                else:
                    return None
    
    def validate_adresse_mitglied(self):
        if self.adresse_mitglied:
            adresse_mitglied = update_adresse_mitglied(self)
            
            if self.postfach == 1 or self.abweichende_objektadresse == 1:
                if self.objekt_adresse:
                    objekt_adresse = update_objekt_adresse(self)
                    return adresse_mitglied, objekt_adresse
                else:
                    objekt_adresse = create_objekt_adresse(self)
                    return adresse_mitglied, objekt_adresse
            else:
                if self.objekt_adresse:
                    self.remove_objekt_adresse()
                return adresse_mitglied, ''
        else:
            address = create_adresse_mitglied(self)
            if self.postfach == 1 or self.abweichende_objektadresse == 1:
                if self.objekt_adresse:
                    objekt_adresse = update_objekt_adresse(self)
                    return address, objekt_adresse
                else:
                    objekt_adresse = create_objekt_adresse(self)
                    return address, objekt_adresse
            else:
                if self.objekt_adresse:
                    self.remove_objekt_adresse()
                return address, ''
    
    def remove_objekt_adresse(self):
        if self.kontakt_solidarmitglied:
            join_mitglied_contact_and_address(self.kontakt_solidarmitglied, '')
        address = frappe.get_doc("Address", self.objekt_adresse)
        address.disabled = 1
        address.links = []
        address.save(ignore_permissions=True)
        return
    
    def remove_solidarmitglied(self):
        contact = frappe.get_doc("Contact", self.kontakt_solidarmitglied)
        contact.links = []
        contact.save(ignore_permissions=True)
        return ''
    
    def check_faktura_kunde(self):
        from mvd.mvd.doctype.kunden.kunden import update_faktura_kunde
        faktura = frappe.db.sql("""SELECT `name` FROM `tabKunden` WHERE `mv_mitgliedschaft` = '{mitgliedschaft}' AND `daten_aus_mitgliedschaft` = 1""".format(mitgliedschaft=self.name), as_dict=True)
        if len(faktura) > 0:
            update_faktura_kunde(mitgliedschaft=self, kunde=faktura[0].name)
    
    def check_for_address_change(self):
        def create_addresschange_doc(address_data):
            addresschange_doc = frappe.get_doc({
                'doctype': 'Addresschange',
                'zusatz_adresse': address_data.get("zusatz_adresse", None),
                'strasse': address_data.get("strasse", None),
                'nummer': address_data.get("nummer", None),
                'nummer_zu': address_data.get("nummer_zu", None),
                'plz': address_data.get("plz", None),
                'ort': address_data.get("ort", None),
                'history_only': 1,
                'effective_on': today(),
                'mv_mitgliedschaft': self.name,
                'mitglied_nr': self.mitglied_nr
            })
            addresschange_doc.insert(ignore_permissions=True)
            addresschange_doc.submit()

            if "MV_MA-unvalidiert" in frappe.get_roles(frappe.session.user):
                self.validierung_notwendig = 1

            return
        
        def has_changed(current, old, objekt=False):
            if objekt:
                old_str = "{0}{1}{2}{3}{4}{5}".format(old.objekt_zusatz_adresse, 
                                                      old.objekt_strasse, 
                                                      old.objekt_hausnummer, 
                                                      old.objekt_nummer_zu, 
                                                      old.objekt_plz, 
                                                      old.objekt_ort)
                new_str = "{0}{1}{2}{3}{4}{5}".format(current.objekt_zusatz_adresse, 
                                                      current.objekt_strasse, 
                                                      current.objekt_hausnummer, 
                                                      current.objekt_nummer_zu, 
                                                      current.objekt_plz, 
                                                      current.objekt_ort)
                return False if old_str == new_str else True
            else:
                old_str = "{0}{1}{2}{3}{4}{5}".format(old.zusatz_adresse, 
                                                      old.strasse, 
                                                      old.nummer, 
                                                      old.nummer_zu, 
                                                      old.plz, 
                                                      old.ort)
                new_str = "{0}{1}{2}{3}{4}{5}".format(current.zusatz_adresse, 
                                                      current.strasse, 
                                                      current.nummer, 
                                                      current.nummer_zu, 
                                                      current.plz, 
                                                      current.ort)
                return False if old_str == new_str else True

        if not self.flags.from_addresschange:
            if self.is_new():
                return True
            
            old_doc = self.get_doc_before_save()
            if old_doc:
                if cint(self.abweichende_objektadresse) != cint(old_doc.abweichende_objektadresse):
                    if cint(self.abweichende_objektadresse) == 1:
                        create_addresschange_doc(address_data={
                            'zusatz_adresse': self.objekt_zusatz_adresse,
                            'strasse': self.objekt_strasse,
                            'nummer': self.objekt_hausnummer,
                            'nummer_zu': self.objekt_nummer_zu,
                            'plz': self.objekt_plz,
                            'ort': self.objekt_ort
                        })
                        return True
                    else:
                        create_addresschange_doc(address_data={
                            'zusatz_adresse': self.zusatz_adresse,
                            'strasse': self.strasse,
                            'nummer': self.nummer,
                            'nummer_zu': self.nummer_zu,
                            'plz': self.plz,
                            'ort': self.ort
                        })
                        return True
                else:
                    if cint(self.abweichende_objektadresse) == 1:
                        if has_changed(self, old_doc, objekt=True):
                            create_addresschange_doc(address_data={
                                'zusatz_adresse': self.objekt_zusatz_adresse,
                                'strasse': self.objekt_strasse,
                                'nummer': self.objekt_hausnummer,
                                'nummer_zu': self.objekt_nummer_zu,
                                'plz': self.objekt_plz,
                                'ort': self.objekt_ort
                            })
                            return True
                    else:
                        if has_changed(self, old_doc):
                            create_addresschange_doc(address_data={
                                'zusatz_adresse': self.zusatz_adresse,
                                'strasse': self.strasse,
                                'nummer': self.nummer,
                                'nummer_zu': self.nummer_zu,
                                'plz': self.plz,
                                'ort': self.ort
                            })
                            return True
        return False
    
    def copy_korrespondenz_to_objektadresse(self):
        self.objekt_zusatz_adresse = self.zusatz_adresse
        self.objekt_strasse = self.strasse
        self.objekt_hausnummer = self.nummer
        self.objekt_nummer_zu = self.nummer_zu
        self.objekt_plz = self.plz
        self.objekt_ort = self.ort
    
    def remove_unnecessary_numbers(self):
        # Hauptmitglied
        if self.tel_m_1 == self.tel_p_1:
            self.tel_p_1 = None
        # Solidarmitglied
        if self.tel_m_2 == self.tel_p_2:
            self.tel_p_2 = None
        # Unabhängiger Debitor
        if self.rg_tel_m == self.rg_tel_p:
            self.rg_tel_p = None

def update_rg_adresse(mitgliedschaft):
    address = frappe.get_doc("Address", mitgliedschaft.rg_adresse)
    if mitgliedschaft.rg_postfach == 1:
        strasse = address_line1 = 'Postfach'
        postfach = 1
    else:
        strasse = address_line1 = (" ").join((str(mitgliedschaft.rg_strasse or ''), str(mitgliedschaft.rg_nummer or ''), str(mitgliedschaft.rg_nummer_zu or '')))
        postfach = 0
    
    is_primary_address = 0
    is_shipping_address = 0
    address_title = mitgliedschaft.mitglied_id
    address_line2 = mitgliedschaft.rg_zusatz_adresse
    sektion = mitgliedschaft.sektion_id
    plz = mitgliedschaft.rg_plz
    postfach_nummer = mitgliedschaft.rg_postfach_nummer
    city = mitgliedschaft.rg_ort
    country = mitgliedschaft.rg_land or 'Schweiz'
    
    address.address_title = address_title
    address.address_line1 = address_line1
    address.address_line2 = address_line2
    address.strasse = strasse
    address.sektion = sektion
    address.pincode = plz
    address.plz = plz
    address.postfach = postfach
    address.postfach_nummer = postfach_nummer
    address.city = city
    address.country = country
    address.is_primary_address = is_primary_address
    address.is_shipping_address = is_shipping_address
    address.adress_id = str(mitgliedschaft.mitglied_id) + "-Rechnung"
    address.disabled = 0
    
    if mitgliedschaft.rg_kunde:
        link_name = mitgliedschaft.rg_kunde
    else:
        link_name = mitgliedschaft.kunde_mitglied
    
    address.links = []
    link = address.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = link_name
    address.save(ignore_permissions=True)
    
    return address.name

def create_rg_adresse(mitgliedschaft):
    existierende_adresse = existierende_adresse_anhand_id(str(mitgliedschaft.mitglied_id) + "-Rechnung")
    if existierende_adresse:
        mitgliedschaft.rg_adresse = existierende_adresse
        return update_rg_adresse(mitgliedschaft)
    
    if mitgliedschaft.rg_postfach == 1:
        strasse = address_line1 = 'Postfach'
        postfach = 1
    else:
        strasse = address_line1 = (" ").join((str(mitgliedschaft.rg_strasse or ''), str(mitgliedschaft.rg_nummer or ''), str(mitgliedschaft.rg_nummer_zu or '')))
        postfach = 0
    
    is_primary_address = 0
    is_shipping_address = 0
    address_title = mitgliedschaft.mitglied_id
    address_line2 = mitgliedschaft.rg_zusatz_adresse
    sektion = mitgliedschaft.sektion_id
    plz = mitgliedschaft.rg_plz
    postfach_nummer = mitgliedschaft.rg_postfach_nummer
    city = mitgliedschaft.rg_ort
    country = mitgliedschaft.rg_land or 'Schweiz'
    
    new_address = frappe.get_doc({
        'doctype': 'Address',
        'address_title': address_title,
        'address_line1': address_line1,
        'address_line2': address_line2,
        'strasse': strasse,
        'sektion': sektion,
        'pincode': plz,
        'plz': plz,
        'postfach': postfach,
        'postfach_nummer': postfach_nummer,
        'city': city,
        'country': country,
        'is_primary_address': is_primary_address,
        'is_shipping_address': is_shipping_address,
        'adress_id': str(mitgliedschaft.mitglied_id) + "-Rechnung"
    })
    
    if mitgliedschaft.rg_kunde:
        link_name = mitgliedschaft.rg_kunde
    else:
        link_name = mitgliedschaft.kunde_mitglied
    
    link = new_address.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = link_name
    
    new_address.insert(ignore_permissions=True)
    frappe.db.commit()
    
    return new_address.name

def update_rg_kontakt(mitgliedschaft):
    contact = frappe.get_doc("Contact", mitgliedschaft.rg_kontakt)
    sektion = mitgliedschaft.sektion_id
    if mitgliedschaft.rg_kunde:
        is_primary_contact = 1
        link_name = mitgliedschaft.rg_kunde
    else:
        is_primary_contact = 0
        link_name = mitgliedschaft.kunde_mitglied
    
    if mitgliedschaft.rg_kundentyp == 'Unternehmen':
        salutation = ''
        company_name = mitgliedschaft.rg_firma
        if not mitgliedschaft.rg_nachname and not mitgliedschaft.rg_vorname:
            first_name = company_name
            last_name = company_name
        else:
            company_name = ''
            salutation = mitgliedschaft.rg_anrede
            first_name = mitgliedschaft.rg_vorname or mitgliedschaft.rg_nachname
            if first_name != mitgliedschaft.rg_nachname:
                last_name = mitgliedschaft.rg_nachname
            else:
                last_name = ''
    else:
        company_name = ''
        salutation = mitgliedschaft.rg_anrede
        first_name = mitgliedschaft.rg_vorname or mitgliedschaft.rg_nachname
        if first_name != mitgliedschaft.rg_nachname:
            last_name = mitgliedschaft.rg_nachname
        else:
            last_name = ''
    contact.first_name = first_name
    contact.last_name = last_name
    contact.salutation = salutation
    contact.sektion = sektion
    contact.company_name = company_name
    contact.is_primary_contact = is_primary_contact
    
    contact.links = []
    link = contact.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = link_name
    
    # email
    contact.email_ids = []
    email_id = mitgliedschaft.rg_e_mail
    if email_id:
        email_row = contact.append("email_ids", {})
        email_row.email_id = email_id
        email_row.is_primary = 1
        
    contact.phone_nos = []
    # private phone
    is_primary_phone = mitgliedschaft.rg_tel_p
    if is_primary_phone:
        is_primary_phone_row = contact.append("phone_nos", {})
        is_primary_phone_row.phone = is_primary_phone
        is_primary_phone_row.is_primary_phone = 1
        
    # mobile phone
    is_primary_mobile_no = mitgliedschaft.rg_tel_m
    if is_primary_mobile_no:
        is_primary_mobile_no_row = contact.append("phone_nos", {})
        is_primary_mobile_no_row.phone = is_primary_mobile_no
        is_primary_mobile_no_row.is_primary_mobile_no = 1
        
    # other (company) phone
    phone = mitgliedschaft.rg_tel_g
    if phone:
        phone_row = contact.append("phone_nos", {})
        phone_row.phone = phone
    
    contact.save(ignore_permissions=True)
    return

def create_rg_kontakt(mitgliedschaft):
    sektion = mitgliedschaft.sektion_id
    if mitgliedschaft.rg_kunde:
        is_primary_contact = 1
        link_name = mitgliedschaft.rg_kunde
    else:
        is_primary_contact = 0
        link_name = mitgliedschaft.kunde_mitglied
    
    if mitgliedschaft.rg_kundentyp == 'Unternehmen':
        salutation = ''
        company_name = mitgliedschaft.rg_firma
        if not mitgliedschaft.rg_nachname and not mitgliedschaft.rg_vorname:
            first_name = company_name
            last_name = mitgliedschaft.rg_nachname or ''
        else:
            company_name = ''
            salutation = mitgliedschaft.rg_anrede
            first_name = mitgliedschaft.rg_vorname or mitgliedschaft.rg_nachname
            if first_name != mitgliedschaft.rg_nachname:
                last_name = mitgliedschaft.rg_nachname
            else:
                last_name = ''
    else:
        company_name = ''
        salutation = mitgliedschaft.rg_anrede
        first_name = mitgliedschaft.rg_vorname or mitgliedschaft.rg_nachname
        if first_name != mitgliedschaft.rg_nachname:
            last_name = mitgliedschaft.rg_nachname
        else:
            last_name = ''
    
    new_contact = frappe.get_doc({
        'doctype': 'Contact',
        'first_name': first_name,
        'last_name': last_name,
        'salutation': salutation,
        'sektion': sektion,
        'company_name': company_name,
        'is_primary_contact': is_primary_contact
    })
    
    link = new_contact.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = link_name
    
    # email
    email_id = mitgliedschaft.rg_e_mail
    if email_id:
        email_row = new_contact.append("email_ids", {})
        email_row.email_id = email_id
        email_row.is_primary = 1
        
    # private phone
    is_primary_phone = mitgliedschaft.rg_tel_p
    if is_primary_phone:
        is_primary_phone_row = new_contact.append("phone_nos", {})
        is_primary_phone_row.phone = is_primary_phone
        is_primary_phone_row.is_primary_phone = 1
        
    # mobile phone
    is_primary_mobile_no = mitgliedschaft.rg_tel_m
    if is_primary_mobile_no:
        is_primary_mobile_no_row = new_contact.append("phone_nos", {})
        is_primary_mobile_no_row.phone = is_primary_mobile_no
        is_primary_mobile_no_row.is_primary_mobile_no = 1
        
    # other (company) phone
    phone = mitgliedschaft.rg_tel_g
    if phone:
        phone_row = new_contact.append("phone_nos", {})
        phone_row.phone = phone
    
    try:
        new_contact.insert(ignore_permissions=True)
        frappe.db.commit()
    except frappe.DuplicateEntryError:
        frappe.local.message_log = []
        mitgliedschaft.rg_kontakt = new_contact.name
        update_rg_kontakt(mitgliedschaft)
        return new_contact.name
    
    return new_contact.name

def update_rg_kunde(mitgliedschaft):
    customer = frappe.get_doc("Customer", mitgliedschaft.rg_kunde)
    if mitgliedschaft.rg_kundentyp == 'Unternehmen':
        customer.customer_name = mitgliedschaft.rg_firma
        customer.customer_addition = mitgliedschaft.rg_zusatz_firma
        customer.customer_type = 'Company'
    else:
        customer.customer_name = (" ").join((mitgliedschaft.rg_vorname or '', mitgliedschaft.rg_nachname or ''))
        customer.customer_addition = ''
        customer.customer_type = 'Individual'
    customer.sektion = mitgliedschaft.sektion_id
    if mitgliedschaft.status_c == 'Interessent*in':
        customer.customer_group = 'Interessent*in'
    else:
        customer.customer_group = 'Mitglied'
    
    customer.save(ignore_permissions=True)
    return

def create_rg_kunde(mitgliedschaft):
    if mitgliedschaft.rg_kundentyp == 'Unternehmen':
        customer_name = mitgliedschaft.rg_firma
        customer_addition = mitgliedschaft.rg_zusatz_firma
        customer_type = 'Company'
    else:
        customer_name = (" ").join((mitgliedschaft.rg_vorname or '', mitgliedschaft.rg_nachname or ''))
        customer_addition = ''
        customer_type = 'Individual'
    
    if mitgliedschaft.status_c == 'Interessent*in':
        customer_group = 'Interessent*in'
    else:
        customer_group = 'Mitglied'
    
    new_customer = frappe.get_doc({
        'doctype': 'Customer',
        'customer_name': customer_name,
        'customer_addition': customer_addition,
        'customer_type': customer_type,
        'sektion': mitgliedschaft.sektion_id,
        'customer_group': customer_group,
        'territory': 'All Territories'
    })
    new_customer.insert(ignore_permissions=True)
    frappe.db.commit()
    return new_customer.name

def create_objekt_adresse(mitgliedschaft):
    existierende_adresse = existierende_adresse_anhand_id(str(mitgliedschaft.mitglied_id) + "-Objekt")
    if existierende_adresse:
        mitgliedschaft.objekt_adresse = existierende_adresse
        return update_objekt_adresse(mitgliedschaft)
    
    strasse = address_line1 = (" ").join((str(mitgliedschaft.objekt_strasse or ''), str(mitgliedschaft.objekt_hausnummer or ''), str(mitgliedschaft.objekt_nummer_zu or '')))
    postfach = 0
    is_primary_address = 0
    is_shipping_address = 0
    address_title = ("-").join((str(mitgliedschaft.mitglied_id), 'Objekt'))
    address_line2 = mitgliedschaft.objekt_zusatz_adresse
    sektion = mitgliedschaft.sektion_id
    plz = mitgliedschaft.objekt_plz
    postfach_nummer = ''
    city = mitgliedschaft.objekt_ort
    
    if not strasse:
        strasse = address_line1 = "Achtung Fehler!"
    if not city:
        city = "Achtung Fehler!"
    
    new_address = frappe.get_doc({
        'doctype': 'Address',
        'address_title': address_title,
        'address_line1': address_line1,
        'address_line2': address_line2,
        'strasse': strasse,
        'sektion': sektion,
        'pincode': plz,
        'plz': plz,
        'postfach': postfach,
        'postfach_nummer': postfach_nummer,
        'city': city,
        'is_primary_address': is_primary_address,
        'is_shipping_address': is_shipping_address,
        'adress_id': str(mitgliedschaft.mitglied_id) + "-Objekt"
    })
    
    link = new_address.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = mitgliedschaft.kunde_mitglied
    
    new_address.insert(ignore_permissions=True)
    frappe.db.commit()
    
    return new_address.name

def update_objekt_adresse(mitgliedschaft):
    address = frappe.get_doc("Address", mitgliedschaft.objekt_adresse)
    strasse = address_line1 = (" ").join((str(mitgliedschaft.objekt_strasse or ''), str(mitgliedschaft.objekt_hausnummer or ''), str(mitgliedschaft.objekt_nummer_zu or '')))
    postfach = 0
    is_primary_address = 0
    is_shipping_address = 0
    address_title = ("-").join((str(mitgliedschaft.mitglied_id), 'Objekt'))
    address_line2 = mitgliedschaft.objekt_zusatz_adresse
    sektion = mitgliedschaft.sektion_id
    plz = mitgliedschaft.objekt_plz
    postfach_nummer = ''
    city = mitgliedschaft.objekt_ort
    
    if not strasse:
        strasse = address_line1 = "Achtung Fehler!"
    if not city:
        city = "Achtung Fehler!"
    
    address.address_title = address_title
    address.address_line1 = address_line1
    address.address_line2 = address_line2
    address.strasse = strasse
    address.sektion = sektion
    address.pincode = plz
    address.plz = plz
    address.postfach = postfach
    address.postfach_nummer = postfach_nummer
    address.city = city
    address.is_primary_address = is_primary_address
    address.is_shipping_address = is_shipping_address
    address.adress_id = str(mitgliedschaft.mitglied_id) + "-Objekt"
    address.disabled = 0
    
    address.links = []
    link = address.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = mitgliedschaft.kunde_mitglied

    try:
        address.save(ignore_permissions=True)
    except frappe.exceptions.TimestampMismatchError:
        # Der Adress-Datensatz wird mit jedem Speichern der Mitgliedschaft aktualisiert.
        # im Falle eines Sektionswechsel mit unbezahlten Rechnungen kann dies dazu führen, dass
        # dieser Prozess paralell als BG-Job ausgeführt wird. Dabei kann es zu einer RaceCondition kommen
        # welche in dieser Exception endet.
        frappe.clear_messages()
        pass
    
    return address.name

def join_mitglied_contact_and_address(contact, address):
    contact = frappe.get_doc("Contact", contact)
    contact.address = address
    try:
        contact.save(ignore_permissions=True)
    except frappe.exceptions.TimestampMismatchError:
        # Der Kontakt-Datensatz wird mit jedem Speichern der Mitgliedschaft aktualisiert.
        # im Falle eines Sektionswechsel mit unbezahlten Rechnungen kann dies dazu führen, dass
        # dieser Prozess paralell als BG-Job ausgeführt wird. Dabei kann es zu einer RaceCondition kommen
        # welche in dieser Exception endet.
        frappe.clear_messages()
        pass
    
def update_adresse_mitglied(mitgliedschaft):
    address = frappe.get_doc("Address", mitgliedschaft.adresse_mitglied)
    if mitgliedschaft.postfach == 1:
        strasse = address_line1 = 'Postfach'
        postfach = 1
    else:
        strasse = address_line1 = (" ").join((str(mitgliedschaft.strasse or ''), str(mitgliedschaft.nummer or ''), str(mitgliedschaft.nummer_zu or '')))
        postfach = 0
    
    is_primary_address = 1
    is_shipping_address = 1
    address_title = mitgliedschaft.mitglied_id
    address_line2 = mitgliedschaft.zusatz_adresse
    sektion = mitgliedschaft.sektion_id
    plz = mitgliedschaft.plz
    postfach_nummer = mitgliedschaft.postfach_nummer
    city = mitgliedschaft.ort
    country = mitgliedschaft.land or 'Schweiz'
    
    address.address_title = address_title
    address.address_line1 = address_line1
    address.address_line2 = address_line2
    address.strasse = strasse
    address.sektion = sektion
    address.pincode = plz
    address.plz = plz
    address.postfach = postfach
    address.postfach_nummer = postfach_nummer
    address.city = city
    address.country = country
    address.is_primary_address = is_primary_address
    address.is_shipping_address = is_shipping_address
    address.adress_id = str(mitgliedschaft.mitglied_id) + "-Mitglied"
    
    address.links = []
    link = address.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = mitgliedschaft.kunde_mitglied

    try:
        address.save(ignore_permissions=True)
    except frappe.exceptions.TimestampMismatchError:
        # Der Adress-Datensatz wird mit jedem Speichern der Mitgliedschaft aktualisiert.
        # im Falle eines Sektionswechsel mit unbezahlten Rechnungen kann dies dazu führen, dass
        # dieser Prozess paralell als BG-Job ausgeführt wird. Dabei kann es zu einer RaceCondition kommen
        # welche in dieser Exception endet.
        frappe.clear_messages()
        pass
    
    return address.name

def create_adresse_mitglied(mitgliedschaft):
    existierende_adresse = existierende_adresse_anhand_id(str(mitgliedschaft.mitglied_id) + "-Mitglied")
    if existierende_adresse:
        mitgliedschaft.adresse_mitglied = existierende_adresse
        return update_adresse_mitglied(mitgliedschaft)
    
    if mitgliedschaft.postfach == 1:
        strasse = address_line1 = 'Postfach'
        postfach = 1
    else:
        strasse = address_line1 = (" ").join((str(mitgliedschaft.strasse or ''), str(mitgliedschaft.nummer or ''), str(mitgliedschaft.nummer_zu or '')))
        postfach = 0
    
    is_primary_address = 1
    is_shipping_address = 1
    address_title = mitgliedschaft.mitglied_id
    address_line2 = mitgliedschaft.zusatz_adresse
    sektion = mitgliedschaft.sektion_id
    plz = mitgliedschaft.plz
    postfach_nummer = mitgliedschaft.postfach_nummer
    city = mitgliedschaft.ort
    country = mitgliedschaft.land or 'Schweiz'
    
    new_address = frappe.get_doc({
        'doctype': 'Address',
        'address_title': address_title,
        'address_line1': address_line1,
        'address_line2': address_line2,
        'strasse': strasse,
        'sektion': sektion,
        'pincode': plz,
        'plz': plz,
        'postfach': postfach,
        'postfach_nummer': postfach_nummer,
        'city': city,
        'country': country,
        'is_primary_address': is_primary_address,
        'is_shipping_address': is_shipping_address,
        'adress_id': str(mitgliedschaft.mitglied_id) + "-Mitglied"
    })
    
    link = new_address.append("links", {})
    link.link_doctype = 'Customer'
    link.link_name = mitgliedschaft.kunde_mitglied
    
    new_address.insert(ignore_permissions=True)
    frappe.db.commit()
    
    return new_address.name

def update_kunde_mitglied(mitgliedschaft, timestamp_mismatch_retry=False):
    customer = frappe.get_doc("Customer", mitgliedschaft.kunde_mitglied)
    if mitgliedschaft.kundentyp == 'Unternehmen':
        customer.customer_name = mitgliedschaft.firma
        customer.customer_addition = mitgliedschaft.zusatz_firma
        customer.customer_type = 'Company'
    else:
        if mitgliedschaft.vorname_1:
            customer.customer_name = (" ").join((mitgliedschaft.vorname_1, mitgliedschaft.nachname_1))
        else:
            customer.customer_name = mitgliedschaft.nachname_1
        customer.customer_addition = ''
        customer.customer_type = 'Individual'
    customer.sektion = mitgliedschaft.sektion_id
    if mitgliedschaft.status_c == 'Interessent*in':
        customer_group = 'Interessent*in'
    else:
        customer_group = 'Mitglied'
    
    # fallback wrong import data
    if customer.customer_name == ' ' and mitgliedschaft.firma:
        customer.customer_name = mitgliedschaft.firma
        customer.customer_addition = mitgliedschaft.zusatz_firma
        customer.customer_type = 'Company'
        frappe.log_error("{0}\n---\n{1}".format('fallback: customer_name was " "', mitgliedschaft.as_json()), 'update_kunde_mitglied')
    
    try:
        customer.save(ignore_permissions=True)
        frappe.db.set_value("Customer", customer.name, "customer_group", customer_group)
    except frappe.TimestampMismatchError as err:
        if not timestamp_mismatch_retry:
            frappe.clear_messages()
            update_kunde_mitglied(mitgliedschaft, timestamp_mismatch_retry=True)

    return
    
def create_kunde_mitglied(mitgliedschaft):
    if mitgliedschaft.kundentyp == 'Unternehmen':
        customer_name = mitgliedschaft.firma
        customer_addition = mitgliedschaft.zusatz_firma
        customer_type = 'Company'
    else:
        if mitgliedschaft.vorname_1:
            customer_name = (" ").join((mitgliedschaft.vorname_1, mitgliedschaft.nachname_1))
        else:
            customer_name = mitgliedschaft.nachname_1
        customer_addition = ''
        customer_type = 'Individual'
    if mitgliedschaft.status_c == 'Interessent*in':
        customer_group = 'Interessent*in'
    else:
        customer_group = 'Mitglied'
    # fallback wrong import data
    if customer_name == ' ' and mitgliedschaft.firma:
        customer_name = mitgliedschaft.firma
        customer_addition = mitgliedschaft.zusatz_firma
        customer_type = 'Company'
        frappe.log_error("{0}\n---\n{1}".format('fallback: customer_name was " "', mitgliedschaft.as_json()), 'create_kunde_mitglied')
    
    new_customer = frappe.get_doc({
        'doctype': 'Customer',
        'customer_name': customer_name,
        'customer_addition': customer_addition,
        'customer_type': customer_type,
        'sektion': mitgliedschaft.sektion_id,
        'customer_group': customer_group,
        'territory': 'All Territories'
    })
    
    new_customer.insert(ignore_permissions=True)
    frappe.db.commit()
    return new_customer.name

def existierende_adresse_anhand_id(adress_id):
    address = False
    adress_lookup = frappe.db.sql("""SELECT `name` FROM `tabAddress` WHERE `adress_id` = '{adress_id}' LIMIT 1""".format(adress_id=adress_id), as_dict=True)
    if len(adress_lookup) > 0:
        address = adress_lookup[0].name
    return address

@frappe.whitelist()
def get_timeline_data(doctype, name):
    '''returns timeline data for the past one year'''
    from frappe.desk.form.load import get_communication_data
    from frappe.utils import add_years, now, add_days, getdate, get_timestamp

    
    out = {}
    fields = 'DATE(`creation`) AS `date`, COUNT(`name`) AS `qty`'
    after = add_years(None, -1).strftime('%Y-%m-%d')
    group_by='GROUP BY DATE(`creation`)'

    # fetch and append data from Version Log
    timeline_items = frappe.db.sql("""SELECT {fields}
        FROM `tabVersion`
        WHERE `ref_doctype` = "{doctype}" AND `docname` = "{name}"
        AND `creation` > '{after}'
        {group_by} ORDER BY `creation` DESC
        """.format(doctype=doctype, name=name, fields=fields,
            group_by=group_by, after=after), as_dict=True)

    for timeline_item in timeline_items:
        timestamp = get_timestamp(timeline_item.date)
        out.update({ timestamp: timeline_item.qty })
    return out

@frappe.whitelist()
def get_uebersicht_html(name):
    mitgliedschaft = frappe.get_doc("Mitgliedschaft", name)
    
    if not mitgliedschaft.validierung_notwendig:
        # vaidiertes mitglied
        col_qty = 1
        
        kunde_mitglied = False
        if mitgliedschaft.kunde_mitglied:
            kunde_mitglied = frappe.get_doc("Customer", mitgliedschaft.kunde_mitglied).as_dict()
        
        kontakt_mitglied = False
        if mitgliedschaft.kontakt_mitglied:
            kontakt_mitglied = frappe.get_doc("Contact", mitgliedschaft.kontakt_mitglied).as_dict()
        
        adresse_mitglied = False
        if mitgliedschaft.adresse_mitglied:
            adresse_mitglied = frappe.get_doc("Address", mitgliedschaft.adresse_mitglied).as_dict()
        
        objekt_adresse = False
        if mitgliedschaft.objekt_adresse:
            objekt_adresse = frappe.get_doc("Address", mitgliedschaft.objekt_adresse).as_dict()
            col_qty += 1
        
        kontakt_solidarmitglied = False
        if cint(mitgliedschaft.hat_solidarmitglied) == 1:
            kontakt_solidarmitglied = frappe.get_doc("Contact", mitgliedschaft.kontakt_solidarmitglied).as_dict()
            col_qty += 1
        
        rg_kunde = False
        if mitgliedschaft.rg_kunde:
            rg_kunde = frappe.get_doc("Customer", mitgliedschaft.rg_kunde).as_dict()
        
        rg_kontakt = False
        if mitgliedschaft.rg_kontakt:
            rg_kontakt = frappe.get_doc("Contact", mitgliedschaft.rg_kontakt).as_dict()
        
        rg_adresse = False
        if mitgliedschaft.rg_adresse:
            rg_adresse = frappe.get_doc("Address", mitgliedschaft.rg_adresse).as_dict()
        
        rg_sep = False
        if mitgliedschaft.abweichende_rechnungsadresse:
            rg_sep = True
            col_qty += 1
        
        rechnungs_kunde = mitgliedschaft.kunde_mitglied
        ueberfaellige_rechnungen = 0
        offene_rechnungen = 0
        
        sektion = frappe.get_doc("Sektion", mitgliedschaft.sektion_id)
        karenzfrist_in_d = sektion.karenzfrist
        ablauf_karenzfrist = add_days(getdate(mitgliedschaft.eintrittsdatum), karenzfrist_in_d)
        if getdate() < ablauf_karenzfrist:
            karenzfrist = False
        else:
            karenzfrist = True
            
        if mitgliedschaft.zuzug:
            zuzug = mitgliedschaft.zuzug
            zuzug_von = mitgliedschaft.zuzug_von
        else:
            zuzug = False
            zuzug_von = False
            
        if mitgliedschaft.wegzug:
            wegzug = mitgliedschaft.wegzug
            wegzug_zu = mitgliedschaft.wegzug_zu
        else:
            wegzug = False
            wegzug_zu = False
        
        if mitgliedschaft.kuendigung:
            kuendigung = mitgliedschaft.kuendigung
        else:
            kuendigung = False

        if mitgliedschaft.bezahltes_mitgliedschaftsjahr:
            bezahltes_mitgliedschaftsjahr = mitgliedschaft.bezahltes_mitgliedschaftsjahr
        else:
            bezahltes_mitgliedschaftsjahr = False

        if mitgliedschaft.mitgliedtyp_c == 'Privat':
            if mitgliedschaft.zahlung_hv:
                hv_status = mitgliedschaft.zahlung_hv
            else:
                hv_status = 'unbezahlt'
        else:
            hv_status = False
        
        if mitgliedschaft.rg_kunde:
            rechnungs_kunde = mitgliedschaft.rg_kunde
        
        ueberfaellige_rechnungen = frappe.db.sql("""SELECT IFNULL(SUM(`outstanding_amount`), 0) AS `open_amount`
                                                    FROM `tabSales Invoice` 
                                                    WHERE `mv_mitgliedschaft` = '{mitgliedschaft}'
                                                    AND `due_date` < CURDATE()
                                                    AND `docstatus` = 1
                                                    AND `sektion_id` = '{sektion}'""".format(mitgliedschaft=mitgliedschaft.name, sektion=mitgliedschaft.sektion_id), as_dict=True)[0].open_amount
        
        offene_rechnungen = frappe.db.sql("""SELECT IFNULL(SUM(`outstanding_amount`), 0) AS `open_amount`
                                            FROM `tabSales Invoice` 
                                            WHERE `mv_mitgliedschaft` = '{mitgliedschaft}'
                                            AND `due_date` >= CURDATE()
                                            AND `docstatus` = 1
                                            AND `sektion_id` = '{sektion}'""".format(mitgliedschaft=mitgliedschaft.name, sektion=mitgliedschaft.sektion_id), as_dict=True)[0].open_amount
        
        if mitgliedschaft.status_c not in ('Anmeldung', 'Online-Anmeldung', 'Interessent*in'):
            eintritt = mitgliedschaft.eintrittsdatum
        else:
            eintritt = mitgliedschaft.eintritt if mitgliedschaft.eintritt else mitgliedschaft.creation
        
        # Anzeigen von Pseudo-Status "Inaktiv (verstorben)" wenn verstorben und Inaktiv
        if mitgliedschaft.verstorben_am and mitgliedschaft.status_c == 'Inaktiv':
            status = "Inaktiv (verstorben)"
        else:
            status = mitgliedschaft.status_c

        haftpflicht = False
        if len(mitgliedschaft.haftpflicht) > 0:
            haftpflicht = []
            for hv in mitgliedschaft.haftpflicht:
                haftpflicht.append(hv.datum.strftime("%d.%m.%Y"))
        
        mandat = []
        for mnd in mitgliedschaft.mandat:
            mandat.append({
                'name': False,
                'datum': mnd.datum.strftime("%d.%m.%Y"),
                'status': ''
            })
        mandate = frappe.get_all('Mandat', filters=get_mandat_filter_fuer_uebersicht(name), fields=['name', 'creation', 'status'], order_by='creation asc')
        for mnd in mandate:
            mandat.append({
                'name': mnd.name,
                'datum': mnd.creation.strftime("%d.%m.%Y"),
                'status': mnd.status
            })
        if not mandat:
            mandat = False

        rsv_mandate = []
        rsv_mandate_list = frappe.get_all('RSVMitglied', filters={'mv_mitgliedschaft': name, 'status': ['not in', ['Gelöscht']]}, fields=['name', 'creation', 'status'], order_by='creation asc')
        for mnd in rsv_mandate_list:
            rsv_mandate.append({
                'name': mnd.name,
                'datum': mnd.creation.strftime("%d.%m.%Y"),
                'status': mnd.status
            })
        if not rsv_mandate:
            rsv_mandate = False

        siedlungsfaelle = False
        siedlungsmandate = False
        adr_egaid = frappe.db.get_value("Mitgliedschaft", name, "adr_egaid")
        if adr_egaid:
            siedlungsfaelle = []
            siedlungsmandate = []
            siedlungen = frappe.get_all('Zugehoerige Gebaeude', filters={'adr_egaid': adr_egaid}, fields=['parent'])
            for siedlung in siedlungen:
                siedlungsfaelle_list = frappe.get_all('Siedlungsfall', filters={'siedlung': siedlung.parent}, fields=['name', 'creation_date', 'siedlungfall_typ'], order_by='creation asc')
                for siedlungsfall in siedlungsfaelle_list:
                    siedlungsfaelle.append({
                        'name': siedlungsfall.name,
                        'datum': siedlungsfall.creation_date.strftime("%d.%m.%Y"),
                        'typ': siedlungsfall.siedlungfall_typ
                    })
                siedlungs_mandat_list = frappe.get_all('RSVMandat', filters={'siedlung': siedlung.parent}, fields=['name', 'creation', 'typ'], order_by='creation asc')
                for siedlungs_mandat in siedlungs_mandat_list:
                    siedlungsmandate.append({
                        'name': siedlungs_mandat.name,
                        'datum': siedlungs_mandat.creation.strftime("%d.%m.%Y"),
                        'typ': siedlungs_mandat.typ
                    })
            if not siedlungsfaelle:
                siedlungsfaelle = False
            if not siedlungsmandate:
                siedlungsmandate = False

        data = {
            'kunde_mitglied': kunde_mitglied,
            'kontakt_mitglied': kontakt_mitglied,
            'adresse_mitglied': adresse_mitglied,
            'objekt_adresse': objekt_adresse,
            'kontakt_solidarmitglied': kontakt_solidarmitglied,
            'rg_kunde': rg_kunde,
            'rg_kontakt': rg_kontakt,
            'rg_adresse': rg_adresse,
            'rg_sep': rg_sep,
            'col_qty': cint(12 / col_qty),
            'allgemein': {
                'status': status,
                'eintritt': eintritt,
                'austritt': mitgliedschaft.austritt,
                'ampelfarbe': mitgliedschaft.ampel_farbe or 'ampelrot',
                'ueberfaellige_rechnungen': ueberfaellige_rechnungen,
                'offene_rechnungen': offene_rechnungen,
                'ablauf_karenzfrist': ablauf_karenzfrist,
                'zuzug': zuzug,
                'wegzug': wegzug,
                'zuzug_von': zuzug_von,
                'wegzug_zu': wegzug_zu,
                'mitgliedtyp_c': mitgliedschaft.mitgliedtyp_c,
                'bezahltes_mitgliedschaftsjahr': bezahltes_mitgliedschaftsjahr,
                'hv_status': hv_status,
                'wichtig': mitgliedschaft.wichtig,
                'kuendigung': kuendigung,
                'validierung': cint(mitgliedschaft.validierung_notwendig),
                'tel_g_1': mitgliedschaft.tel_g_1 or '',
                'tel_g_2': mitgliedschaft.tel_g_2 or '',
                'rg_tel_g': mitgliedschaft.rg_tel_g or '',
                'ist_geschenkmitgliedschaft': mitgliedschaft.ist_geschenkmitgliedschaft,
                'language': mitgliedschaft.language or 'de',
                'sektion': mitgliedschaft.sektion_id,
                'region': '({0})'.format(mitgliedschaft.region) if mitgliedschaft.region else '',
                'mitglied_nr': mitgliedschaft.mitglied_nr,
                'mitglied_id': mitgliedschaft.name,
                'mandat': mandat,
                'haftpflicht': haftpflicht,
                'rsv_mandate': rsv_mandate,
                'siedlungsfaelle': siedlungsfaelle,
                'siedlungsmandate': siedlungsmandate
            }
        }
        
        return frappe.render_template('templates/includes/mitgliedschaft_overview.html', data)
    else:
        # unvaidiertes mitglied
        col_qty = 1
        allgemein = False
        mitglied = False
        solidarmitglied = False
        korrespondenzadresse = False
        objektadresse = False
        rechnungsempfaenger = False
        rechnungsadresse = False
        if mitgliedschaft.zuzug:
            zuzug = mitgliedschaft.zuzug
            zuzug_von = mitgliedschaft.zuzug_von
        else:
            zuzug = False
            zuzug_von = False
        
        if mitgliedschaft.status_c not in ('Anmeldung', 'Online-Anmeldung', 'Interessent*in'):
            eintritt = mitgliedschaft.eintrittsdatum
        else:
            eintritt = mitgliedschaft.eintritt if mitgliedschaft.eintritt else mitgliedschaft.creation
            
        if mitgliedschaft.bezahltes_mitgliedschaftsjahr:
            bezahltes_mitgliedschaftsjahr = mitgliedschaft.bezahltes_mitgliedschaftsjahr
        else:
            bezahltes_mitgliedschaftsjahr = False
        
        mandat_unval = []
        for mnd in mitgliedschaft.mandat:
            mandat_unval.append({
                'name': False,
                'datum': mnd.datum.strftime("%d.%m.%Y"),
                'status': ''
            })
        mandate_unval = frappe.get_all('Mandat', filters=get_mandat_filter_fuer_uebersicht(name), fields=['name', 'creation', 'status'], order_by='creation asc')
        for mnd in mandate_unval:
            mandat_unval.append({
                'name': mnd.name,
                'datum': mnd.creation.strftime("%d.%m.%Y"),
                'status': mnd.status
            })
        if not mandat_unval:
            mandat_unval = False

        allgemein = {
            'status': mitgliedschaft.status_c,
            'mitgliedtyp': mitgliedschaft.mitgliedtyp_c,
            'eintritt': eintritt,
            'bezahltes_mitgliedschaftsjahr': bezahltes_mitgliedschaftsjahr,
            'kuendigung': mitgliedschaft.kuendigung or False,
            'ist_geschenkmitgliedschaft': mitgliedschaft.ist_geschenkmitgliedschaft,
            'language': mitgliedschaft.language or 'de',
            'sektion': mitgliedschaft.sektion_id,
            'region': '({0})'.format(mitgliedschaft.region) if mitgliedschaft.region else '',
            'mitglied_nr': mitgliedschaft.mitglied_nr,
            'wichtig': mitgliedschaft.wichtig,
            'zuzug': zuzug,
            'zuzug_von': zuzug_von,
            'mandat': mandat_unval
        }
        
        # Hauptmitglied
        if mitgliedschaft.kundentyp == 'Einzelperson':
            mitglied = {
                'firma': False,
                'zusatz_firma': False,
                'anrede': mitgliedschaft.anrede_c if mitgliedschaft.anrede_c else False,
                'vorname': mitgliedschaft.vorname_1 if mitgliedschaft.vorname_1 else False,
                'nachname': mitgliedschaft.nachname_1,
                'tel_p': mitgliedschaft.tel_p_1 if mitgliedschaft.tel_p_1 else False,
                'tel_m': mitgliedschaft.tel_m_1 if mitgliedschaft.tel_m_1 else False,
                'tel_g': mitgliedschaft.tel_g_1 if mitgliedschaft.tel_g_1 else False,
                'mail': mitgliedschaft.e_mail_1 if mitgliedschaft.e_mail_1 else False
            }
        else:
            mitglied = {
                'firma': mitgliedschaft.firma,
                'zusatz_firma': mitgliedschaft.zusatz_firma if mitgliedschaft.zusatz_firma else False,
                'anrede': mitgliedschaft.anrede_c if mitgliedschaft.anrede_c else False,
                'vorname': mitgliedschaft.vorname_1 if mitgliedschaft.vorname_1 else False,
                'nachname': mitgliedschaft.nachname_1,
                'tel_p': mitgliedschaft.tel_p_1 if mitgliedschaft.tel_p_1 else False,
                'tel_m': mitgliedschaft.tel_m_1 if mitgliedschaft.tel_m_1 else False,
                'tel_g': mitgliedschaft.tel_g_1 if mitgliedschaft.tel_g_1 else False,
                'mail': mitgliedschaft.e_mail_1 if mitgliedschaft.e_mail_1 else False
            }
        
        # Solidarmitglied
        if cint(mitgliedschaft.hat_solidarmitglied) == 1:
            solidarmitglied = {
                'anrede': mitgliedschaft.anrede_2 if mitgliedschaft.anrede_2 else False,
                'nachname': mitgliedschaft.nachname_2,
                'vorname': mitgliedschaft.vorname_2 if mitgliedschaft.vorname_2 else False,
                'tel_p': mitgliedschaft.tel_p_2 if mitgliedschaft.tel_p_2 else False,
                'tel_m': mitgliedschaft.tel_m_2 if mitgliedschaft.tel_m_2 else False,
                'tel_g': mitgliedschaft.tel_g_2 if mitgliedschaft.tel_g_2 else False,
                'mail': mitgliedschaft.e_mail_2 if mitgliedschaft.e_mail_2 else False
            }
            col_qty += 1
        
        # Korrespondenzadresse
        korrespondenzadresse = {
            'zusatz': mitgliedschaft.zusatz_adresse if mitgliedschaft.zusatz_adresse else False,
            'strasse': mitgliedschaft.strasse if mitgliedschaft.strasse else False,
            'nummer': mitgliedschaft.nummer if mitgliedschaft.nummer else False,
            'nummer_zu': mitgliedschaft.nummer_zu if mitgliedschaft.nummer_zu else False,
            'postfach': 1 if cint(mitgliedschaft.postfach) == 1 else 0,
            'postfach_nummer': mitgliedschaft.postfach_nummer if mitgliedschaft.postfach_nummer else False,
            'plz': mitgliedschaft.plz,
            'ort': mitgliedschaft.ort
        }
        
        # Objektadresse
        if cint(mitgliedschaft.abweichende_objektadresse) == 1:
            objektadresse = {
                'zusatz': mitgliedschaft.objekt_zusatz_adresse if mitgliedschaft.objekt_zusatz_adresse else False,
                'strasse': mitgliedschaft.objekt_strasse if mitgliedschaft.objekt_strasse else False,
                'nummer': mitgliedschaft.objekt_hausnummer if mitgliedschaft.objekt_hausnummer else False,
                'nummer_zu': mitgliedschaft.objekt_nummer_zu if mitgliedschaft.objekt_nummer_zu else False,
                'plz': mitgliedschaft.objekt_plz,
                'ort': mitgliedschaft.objekt_ort
            }
        else:
            objektadresse = korrespondenzadresse
        col_qty += 1
        
        # Rechnungsadresse
        if cint(mitgliedschaft.abweichende_rechnungsadresse) == 1:
            rechnungsadresse = {
                'zusatz': mitgliedschaft.rg_zusatz_adresse if mitgliedschaft.rg_zusatz_adresse else False,
                'strasse': mitgliedschaft.rg_strasse if mitgliedschaft.rg_strasse else False,
                'nummer': mitgliedschaft.rg_nummer if mitgliedschaft.rg_nummer else False,
                'nummer_zu': mitgliedschaft.rg_nummer_zu if mitgliedschaft.rg_nummer_zu else False,
                'postfach': 1 if cint(mitgliedschaft.rg_postfach) == 1 else 0,
                'postfach_nummer': mitgliedschaft.rg_postfach_nummer if mitgliedschaft.rg_postfach_nummer else False,
                'plz': mitgliedschaft.rg_plz,
                'ort': mitgliedschaft.rg_ort
            }
            col_qty += 1
        
        # Rechnungsempfänger
        if cint(mitgliedschaft.unabhaengiger_debitor) == 1:
            if mitgliedschaft.rg_kundentyp == 'Einzelperson':
                rechnungsempfaenger = {
                    'firma': False,
                    'zusatz_firma': False,
                    'anrede': mitgliedschaft.rg_anrede if mitgliedschaft.rg_anrede else False,
                    'vorname': mitgliedschaft.rg_vorname if mitgliedschaft.rg_vorname else False,
                    'nachname': mitgliedschaft.rg_nachname,
                    'tel_p': mitgliedschaft.rg_tel_p if mitgliedschaft.rg_tel_p else False,
                    'tel_m': mitgliedschaft.rg_tel_m if mitgliedschaft.rg_tel_m else False,
                    'tel_g': mitgliedschaft.rg_tel_g if mitgliedschaft.rg_tel_g else False,
                    'mail': mitgliedschaft.rg_e_mail if mitgliedschaft.rg_e_mail else False
                }
            else:
                rechnungsempfaenger = {
                    'firma': mitgliedschaft.rg_firma if mitgliedschaft.rg_firma else False,
                    'zusatz_firma': mitgliedschaft.rg_zusatz_firma if mitgliedschaft.rg_zusatz_firma else False,
                    'anrede': mitgliedschaft.rg_anrede if mitgliedschaft.rg_anrede else False,
                    'vorname': mitgliedschaft.rg_vorname if mitgliedschaft.rg_vorname else False,
                    'nachname': mitgliedschaft.rg_nachname,
                    'tel_p': mitgliedschaft.rg_tel_p if mitgliedschaft.rg_tel_p else False,
                    'tel_m': mitgliedschaft.rg_tel_m if mitgliedschaft.rg_tel_m else False,
                    'tel_g': mitgliedschaft.rg_tel_g if mitgliedschaft.rg_tel_g else False,
                    'mail': mitgliedschaft.rg_e_mail if mitgliedschaft.rg_e_mail else False
                }
        
        data = {
            'col_qty': cint(12 / col_qty),
            'allgemein': allgemein,
            'mitglied': mitglied,
            'solidarmitglied': solidarmitglied,
            'korrespondenzadresse': korrespondenzadresse,
            'objektadresse': objektadresse,
            'rechnungsempfaenger': rechnungsempfaenger,
            'rechnungsadresse': rechnungsadresse
        }
        
        return frappe.render_template('templates/includes/mitgliedschaft_overview_unvalidiert.html', data)

@frappe.whitelist()
def sektionswechsel(mitgliedschaft, neue_sektion, zuzug_per, zuzug_info=None):
    info_text_neu = ""
    if zuzug_info:
        info_text_neu = "Hinweis von der Wegzugssektion:\n{zuzug_info}\n\n".format(zuzug_info=zuzug_info)
    
    wegzugs_mitgliedschaft_id = mitgliedschaft
    
    sperrliste = []
    if cint(frappe.db.get_single_value('Service Plattform API', 'pre_one_aktivierung')) == 1:
        sperrliste.append('ZH')

    if str(get_sektion_code(neue_sektion)) not in sperrliste:
        # Pseudo Sektion handling
        if cint(frappe.db.get_value("Sektion", neue_sektion, "pseudo_sektion")) == 1:
            # Update Wegzugs-Mitglied
            mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
            mitgliedschaft.wegzug = today()
            mitgliedschaft.wegzug_zu = neue_sektion
            mitgliedschaft.zuzug_id = 'pseudo_sektion'
            mitgliedschaft.sektionswechsel_beantragt = 1
            status_change_log = mitgliedschaft.append("status_change", {})
            status_change_log.datum = today()
            status_change_log.status_alt = mitgliedschaft.status_c
            status_change_log.status_neu = "Wegzug"
            status_change_log.grund = "Sektionswechsel zu {0}".format(neue_sektion)
            mitgliedschaft.status_c = "Wegzug"
            mitgliedschaft.letzte_bearbeitung_von = 'User'
            mitgliedschaft.save(ignore_permissions=True)
            frappe.db.commit()
            return {
                    'status': 200,
                    'new_id': 'pseudo_sektion'
                }
        
        try:
            # erstelle Mitgliedschaft in Zuzugs-Sektion
            mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
            new_mitgliedschaft = frappe.copy_doc(mitgliedschaft)
            new_mitgliedschaft.mitglied_id = ''
            new_mitgliedschaft.zuzug_von = new_mitgliedschaft.sektion_id
            new_mitgliedschaft.sektion_id = neue_sektion
            new_mitgliedschaft.status_c = 'Zuzug'
            new_mitgliedschaft.zuzug = zuzug_per
            new_mitgliedschaft.wegzug = ''
            new_mitgliedschaft.wegzug_zu = ''
            new_mitgliedschaft.wegzug_id = mitgliedschaft.name
            new_mitgliedschaft.kunde_mitglied = ''
            new_mitgliedschaft.kontakt_mitglied = ''
            new_mitgliedschaft.adresse_mitglied = ''
            new_mitgliedschaft.adress_id_mitglied = ''
            new_mitgliedschaft.kontakt_solidarmitglied = ''
            new_mitgliedschaft.objekt_adresse = ''
            new_mitgliedschaft.adress_id_objekt = ''
            new_mitgliedschaft.rg_kunde = ''
            new_mitgliedschaft.rg_kontakt = ''
            new_mitgliedschaft.rg_adresse = ''
            new_mitgliedschaft.online_haftpflicht = 0
            new_mitgliedschaft.online_gutschrift = None
            new_mitgliedschaft.online_betrag = None
            new_mitgliedschaft.datum_online_verbucht = None
            new_mitgliedschaft.datum_online_gutschrift = None
            new_mitgliedschaft.online_payment_method = None
            new_mitgliedschaft.online_payment_id = None
            new_mitgliedschaft.adress_id_rg = ''
            new_mitgliedschaft.validierung_notwendig = 0
            new_mitgliedschaft.letzte_bearbeitung_von = 'SP'
            new_mitgliedschaft.region_manuell = 0
            new_mitgliedschaft.region = None
            new_mitgliedschaft.status_change = []
            new_mitgliedschaft.haftpflicht = []
            new_mitgliedschaft.mandat = []
            new_mitgliedschaft.zuzug_massendruck = 0
            new_mitgliedschaft.zuzugs_rechnung = None
            new_mitgliedschaft.zuzug_korrespondenz = None
            new_mitgliedschaft.reduzierter_betrag = 0
            new_mitgliedschaft.reduzierung_bis = None
            new_mitgliedschaft.reduzierte_mitgliedschaft = 0
            new_mitgliedschaft.m_w_retouren_offen = 0
            new_mitgliedschaft.m_w_anzahl = 0
            new_mitgliedschaft.austritt = None
            alter_text = new_mitgliedschaft.wichtig or ""
            new_mitgliedschaft.wichtig = info_text_neu + alter_text # Informationstext übergabe
            new_mitgliedschaft.insert(ignore_permissions=True)
            
            frappe.db.commit()
            
            # erstelle ggf. neue Rechnung
            mit_rechnung = False
            if new_mitgliedschaft.bezahltes_mitgliedschaftsjahr < cint(now().split("-")[0]):
                if new_mitgliedschaft.naechstes_jahr_geschuldet == 1:
                    mit_rechnung = create_mitgliedschaftsrechnung(new_mitgliedschaft.name, mitgliedschaft_obj=new_mitgliedschaft, jahr=cint(now().split("-")[0]), submit=True, attach_as_pdf=True, druckvorlage=get_druckvorlagen(sektion=neue_sektion, dokument='Zuzug mit EZ', mitgliedtyp=new_mitgliedschaft.mitgliedtyp_c, reduzierte_mitgliedschaft=new_mitgliedschaft.reduzierte_mitgliedschaft, language=new_mitgliedschaft.language)['default_druckvorlage'])
            
            # markiere neue Mitgliedschaft als zu validieren
            new_mitgliedschaft = frappe.get_doc("Mitgliedschaft", new_mitgliedschaft.name)
            new_mitgliedschaft.validierung_notwendig = 1
            new_mitgliedschaft.letzte_bearbeitung_von = 'User'
            if mit_rechnung:
                new_mitgliedschaft.zuzugs_rechnung = mit_rechnung
            else:
                druckvorlage = frappe.get_doc("Druckvorlage", get_druckvorlagen(sektion=neue_sektion, dokument='Zuzug ohne EZ', mitgliedtyp=new_mitgliedschaft.mitgliedtyp_c, reduzierte_mitgliedschaft=new_mitgliedschaft.reduzierte_mitgliedschaft, language=new_mitgliedschaft.language)['default_druckvorlage'])
                _new_korrespondenz = frappe.copy_doc(druckvorlage)
                _new_korrespondenz.doctype = 'Korrespondenz'
                _new_korrespondenz.sektion_id = new_mitgliedschaft.sektion_id
                _new_korrespondenz.titel = 'Zuzug ohne EZ'
                
                new_korrespondenz = frappe._dict(_new_korrespondenz.as_dict())
                keys_to_remove = [
                    'mitgliedtyp_c',
                    'validierungsstring',
                    'language',
                    'reduzierte_mitgliedschaft',
                    'dokument',
                    'default',
                    'deaktiviert',
                    'seite_1_qrr',
                    'seite_1_qrr_spende_hv',
                    'seite_2_qrr',
                    'seite_2_qrr_spende_hv',
                    'seite_3_qrr',
                    'seite_3_qrr_spende_hv',
                    'blatt_2_info_mahnung',
                    'tipps_mahnung'
                ]
                for key in keys_to_remove:
                    try:
                        new_korrespondenz.pop(key)
                    except:
                        pass
                
                new_korrespondenz['mv_mitgliedschaft'] = new_mitgliedschaft.name
                new_korrespondenz['massenlauf'] = 0
                
                new_korrespondenz = frappe.get_doc(new_korrespondenz)
                new_korrespondenz.insert(ignore_permissions=True)
                frappe.db.commit()
                
                new_mitgliedschaft.zuzug_korrespondenz = new_korrespondenz.name
            
            new_mitgliedschaft.save(ignore_permissions=True)

            # Update Wegzugs-Mitglied
            alter_text = mitgliedschaft.wichtig or ""
            mitgliedschaft.wichtig = info_text_neu + alter_text # Informationstext übergabe
            mitgliedschaft.wegzug = today()
            mitgliedschaft.wegzug_zu = neue_sektion
            mitgliedschaft.zuzug_id = new_mitgliedschaft.name
            mitgliedschaft.sektionswechsel_beantragt = 1
            status_change_log = mitgliedschaft.append("status_change", {})
            status_change_log.datum = today()
            status_change_log.status_alt = mitgliedschaft.status_c
            status_change_log.status_neu = "Wegzug"
            status_change_log.grund = "Sektionswechsel zu {0}".format(neue_sektion)
            mitgliedschaft.status_c = "Wegzug"
            mitgliedschaft.letzte_bearbeitung_von = 'User'
            mitgliedschaft.save(ignore_permissions=True)
            
            return {
                'status': 200,
                'new_id': new_mitgliedschaft.name
            }
            
        except Exception as err:
            frappe.log_error("{0}\n\n{1}\n\n{2}".format(err, frappe.utils.get_traceback(), new_mitgliedschaft.as_dict()), 'Sektionswechsel')
            frappe.db.set_value("Mitgliedschaft", wegzugs_mitgliedschaft_id, "sektionswechsel_beantragt", 1)
            return {
                'status': 500,
                'error': str(err)
            }
    else:
        # Sektionswechsel nach ZH --> kein neues Mtiglied in ERPNext, Meldung Sektionswechsel erfolgt vie validate Trigger von Mitgliedschaft
        # Sobald ZH neues Mitglied verarbeitet erhält ERPNext via SP eine Neuanlage von/für ZH und ist mittels Freizügigkeitsabfrage wieder verfügbar

        # Update Wegzugs-Mitglied
        mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
        mitgliedschaft.wegzug = today()
        mitgliedschaft.wegzug_zu = "MVZH"
        mitgliedschaft.zuzug_id = "MVZH"
        mitgliedschaft.sektionswechsel_beantragt = 1
        status_change_log = mitgliedschaft.append("status_change", {})
        status_change_log.datum = today()
        status_change_log.status_alt = mitgliedschaft.status_c
        status_change_log.status_neu = "Wegzug"
        status_change_log.grund = "Sektionswechsel zu MVZH"
        mitgliedschaft.status_c = "Wegzug"
        mitgliedschaft.letzte_bearbeitung_von = 'User'
        mitgliedschaft.save(ignore_permissions=True)
        return {
                'status': 200,
                'new_id': 'MVZH'
            }

@frappe.whitelist()
def create_mitgliedschaftsrechnung(
    mitgliedschaft, mitgliedschaft_obj=False,
    jahr=None, bezahlt=False, bezahl_datum=None,
    submit=False, attach_as_pdf=False,
    ignore_stichtage=False, inkl_hv=True,
    hv_bar_bezahlt=False, druckvorlage=False,
    massendruck=False, eigene_items=False,
    rechnungs_artikel=None, rechnungs_jahresversand=None,
    geschenk_reset=False, fast_mode=False,
    as_bg_job=False, zahlungsart=None, rechnungs_bankkonto=None):
    if as_bg_job:
        sektion_id = mitgliedschaft_obj.sektion_id if mitgliedschaft_obj else frappe.get_value("Mitgliedschaft", mitgliedschaft, "sektion_id")
        company = frappe.get_cached_value("Sektion", sektion_id, "company")
        rechnungs_bankkonto = get_rechnungs_bankkonto(company, rechnungs_bankkonto)
        args = {
                'mitgliedschaft': mitgliedschaft,
                'mitgliedschaft_obj': mitgliedschaft_obj,
                'jahr': jahr,
                'bezahlt': bezahlt,
                'submit': submit,
                'attach_as_pdf': attach_as_pdf,
                'ignore_stichtage': ignore_stichtage,
                'inkl_hv': inkl_hv,
                'hv_bar_bezahlt': hv_bar_bezahlt,
                'druckvorlage': druckvorlage,
                'massendruck': massendruck,
                'eigene_items': eigene_items,
                'rechnungs_artikel': rechnungs_artikel,
                'rechnungs_jahresversand': rechnungs_jahresversand,
                'geschenk_reset': geschenk_reset,
                'fast_mode': fast_mode,
                'as_bg_job': False,
                'bezahl_datum': bezahl_datum,
                'zahlungsart': zahlungsart,
                'rechnungs_bankkonto': rechnungs_bankkonto
            }
        enqueue("mvd.mvd.doctype.mitgliedschaft.mitgliedschaft.create_mitgliedschaftsrechnung", queue='short', job_name='Erstelle Mitgliedschaftsrechnung {0}'.format(mitgliedschaft), timeout=5000, **args)
        return 'Erstelle Mitgliedschaftsrechnung {0}'.format(mitgliedschaft)
    
    if not mitgliedschaft_obj:
        mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
    else:
        mitgliedschaft = mitgliedschaft_obj
    sektion = frappe.get_doc("Sektion", mitgliedschaft.sektion_id)
    company = frappe.get_doc("Company", sektion.company)
    rechnungs_bankkonto = get_rechnungs_bankkonto(company.name, rechnungs_bankkonto)
    if not mitgliedschaft.rg_kunde:
        customer = mitgliedschaft.kunde_mitglied
        contact = mitgliedschaft.kontakt_mitglied
        if not mitgliedschaft.rg_adresse:
            address = mitgliedschaft.adresse_mitglied
        else:
            address = mitgliedschaft.rg_adresse
    else:
        customer = mitgliedschaft.rg_kunde
        address = mitgliedschaft.rg_adresse
        contact = mitgliedschaft.rg_kontakt
    
    if not eigene_items or cint(eigene_items) == 0:
        # finde passenden Artikel
        if mitgliedschaft.mitgliedtyp_c == 'Privat':
            item = [{"item_code": sektion.mitgliedschafts_artikel,"qty": 1, "cost_center": company.cost_center}]
            if not ignore_stichtage:
                reduziert_ab = getdate(getdate(today()).strftime("%Y") + "-" + getdate(sektion.reduzierter_mitgliederbeitrag).strftime("%m") + "-" + getdate(sektion.reduzierter_mitgliederbeitrag).strftime("%d"))
                gratis_ab = getdate(getdate(today()).strftime("%Y") + "-" + getdate(sektion.gratis_bis_ende_jahr).strftime("%m") + "-" + getdate(sektion.gratis_bis_ende_jahr).strftime("%d"))
                if getdate(today()) >= reduziert_ab:
                    item = [{"item_code": sektion.mitgliedschafts_artikel_reduziert,"qty": 1, "cost_center": company.cost_center}]
                    if getdate(today()) >= gratis_ab:
                        item = [
                            {"item_code": sektion.mitgliedschafts_artikel_gratis,"qty": 1, "cost_center": company.cost_center},
                            {"item_code": sektion.mitgliedschafts_artikel,"qty": 1, "cost_center": company.cost_center}
                        ]
                        jahr = cint(getdate(today()).strftime("%Y")) + 1
            
            # prüfe Beitrittsgebühr
            if cint(mitgliedschaft.bezahltes_mitgliedschaftsjahr) == 0 and sektion.mitgliedschafts_artikel_beitritt:
                item.append({"item_code": sektion.mitgliedschafts_artikel_beitritt,"qty": 1, "cost_center": company.cost_center})
        
        if mitgliedschaft.mitgliedtyp_c == 'Geschäft':
            artikel_geschaeft = get_mitgliedschafts_artikel_geschaeft(sektion, mitgliedschaft.mvb_typ)
            item = [{"item_code": artikel_geschaeft,"qty": 1, "cost_center": company.cost_center}]
            # prüfe gratis ab stichtag
            gratis_ab = getdate(getdate(today()).strftime("%Y") + "-" + getdate(sektion.gratis_bis_ende_jahr).strftime("%m") + "-" + getdate(sektion.gratis_bis_ende_jahr).strftime("%d"))
            if getdate(today()) >= gratis_ab:
                item = [
                    {"item_code": sektion.mitgliedschafts_artikel_gratis,"qty": 1, "cost_center": company.cost_center},
                    {"item_code": artikel_geschaeft,"qty": 1, "cost_center": company.cost_center}
                ]
                jahr = cint(getdate(today()).strftime("%Y")) + 1
            # prüfe Beitrittsgebühr
            if cint(mitgliedschaft.bezahltes_mitgliedschaftsjahr) == 0 and sektion.mitgliedschafts_artikel_beitritt_geschaeft:
                item.append({"item_code": sektion.mitgliedschafts_artikel_beitritt_geschaeft,"qty": 1, "cost_center": company.cost_center})
    else:
        rechnungs_artikel = json.loads(rechnungs_artikel)
        for item in rechnungs_artikel:
            del item['__islocal']
            # ~ item['qty'] = 1
            item['cost_center'] = company.cost_center
        item = rechnungs_artikel
        # ~ frappe.throw(rechnungs_artikel)
    
    if mitgliedschaft.status_c == 'Interessent*in':
        exclude_from_payment_reminder_until = '2099-12-31'
    else:
        exclude_from_payment_reminder_until = ''
    
    sinv = frappe.get_doc({
        "doctype": "Sales Invoice",
        "ist_mitgliedschaftsrechnung": 1,
        "mv_mitgliedschaft": mitgliedschaft.name,
        "company": sektion.company,
        "rechnungs_bankkonto": rechnungs_bankkonto,
        "cost_center": company.cost_center,
        "customer": customer,
        "customer_address": address,
        "contact_person": contact,
        'mitgliedschafts_jahr': jahr or cint(getdate(today()).strftime("%Y")),
        'posting_date': bezahl_datum if bezahl_datum else today(),
        'set_posting_time': 1,
        'due_date': add_days(bezahl_datum, 30) if bezahl_datum else add_days(today(), 30),
        'debit_to': company.default_receivable_account,
        'sektions_code': str(sektion.sektion_id) or '00',
        'sektion_id': mitgliedschaft.sektion_id,
        "items": item,
        "druckvorlage": druckvorlage if druckvorlage else '',
        "exclude_from_payment_reminder_until": exclude_from_payment_reminder_until,
        "rechnungs_jahresversand": rechnungs_jahresversand,
        "allocate_advances_automatically": 1 if rechnungs_jahresversand else 0,
        "fast_mode": 1 if fast_mode else 0
    })
    
    sinv.flags['create_mitgliedschaftsrechnung_block'] = True
    sinv.insert(ignore_permissions=True)
    sinv.esr_reference = get_qrr_reference(sales_invoice=sinv.name)
    sinv.save(ignore_permissions=True)
    
    if bezahlt:
        if zahlungsart == 'Zahlungsterminal':
            pos_profile = frappe.get_doc("POS Profile", sektion.pos_zahlungsterminal or sektion.pos_barzahlung)
        else:
            pos_profile = frappe.get_doc("POS Profile", sektion.pos_barzahlung)
        sinv.is_pos = 1
        sinv.pos_profile = pos_profile.name
        row = sinv.append('payments', {})
        row.mode_of_payment = pos_profile.payments[0].mode_of_payment
        row.account = pos_profile.payments[0].account
        row.type = pos_profile.payments[0].type
        row.amount = sinv.grand_total
        sinv.save(ignore_permissions=True)
    
    if massendruck:
        frappe.db.set_value("Mitgliedschaft", mitgliedschaft.name, "rg_massendruck", sinv.name)
        frappe.db.set_value("Mitgliedschaft", mitgliedschaft.name, "rg_massendruck_vormerkung", 1)
        frappe.db.commit()
        """
            #1687
            Es kommt immer wieder mal vor, dass die Massenlauf-Vormerkungen nicht sauber gesetzt werden.
            Hier wird zwischenzeitlich ein Log eingeführt um dem Problem auf die Schliche zu kommen.
        """
        rg_massenlauf_log(mitglied=mitgliedschaft.name, sinv=sinv.name, vormerkung=1)
    
    if submit:
        # submit workaround weil submit ignore_permissions=True nicht kennt
        sinv.docstatus = 1
        sinv.flags['create_mitgliedschaftsrechnung_block'] = False
        sinv.save(ignore_permissions=True)
    
    if inkl_hv and mitgliedschaft.mitgliedtyp_c != 'Geschäft':
        bezugsjahr = jahr or cint(getdate(today()).strftime("%Y"))
        fr_rechnung = create_hv_fr(mitgliedschaft=mitgliedschaft.name, sales_invoice=sinv.name, bezahlt=hv_bar_bezahlt, bezahl_datum=bezahl_datum, bezugsjahr=bezugsjahr, zahlungsart=zahlungsart, rechnungs_bankkonto=sinv.rechnungs_bankkonto)
    
    if attach_as_pdf:
        # add doc signature to allow print
        frappe.form_dict.key = sinv.get_signature()
        
        # erstellung Rechnungs PDF
        output = PdfFileWriter()
        output = frappe.get_print("Sales Invoice", sinv.name, 'Automatisierte Mitgliedschaftsrechnung', as_pdf = True, output = output, ignore_zugferd=True)
        
        file_name = "{sinv}_{datetime}".format(sinv=sinv.name, datetime=now().replace(" ", "_"))
        file_name = file_name.split(".")[0]
        file_name = file_name.replace(":", "-")
        file_name = file_name + ".pdf"
        
        filedata = get_file_data_from_writer(output)
        
        _file = frappe.get_doc({
            "doctype": "File",
            "file_name": file_name,
            "folder": "Home/Attachments",
            "is_private": 1,
            "content": filedata,
            "attached_to_doctype": 'Mitgliedschaft',
            "attached_to_name": mitgliedschaft.name
        })
        
        _file.save(ignore_permissions=True)
    
    if geschenk_reset:
        frappe.db.set_value("Mitgliedschaft", mitgliedschaft.name, 'geschenk_reset_rechnung', sinv.name)
    
    return sinv.name

@frappe.whitelist()
def make_kuendigungs_prozess(mitgliedschaft,kuendigung_am, datum_kuendigung, massenlauf, druckvorlage, grund='Ohne Begründung'):
    if "MV_MA" not in frappe.get_roles():
        frappe.throw("Sie haben keine Berechtigung zur Ausführung dieser Aktion.", frappe.PermissionError)
    # erfassung Kündigung
    mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
    mitgliedschaft.kuendigung = datum_kuendigung
    mitgliedschaft.kuendigung_am = kuendigung_am
    new_line = ''
    if mitgliedschaft.wichtig:
        new_line = '\n'
        mitgliedschaft.wichtig += '\nKündigungsgrund: {0}'.format(grund)
    else:
        mitgliedschaft.wichtig = 'Kündigungsgrund: {0}'.format(grund)
    
    # erstelle status change log und Status-Änderung
    change_log_row = mitgliedschaft.append('status_change', {})
    change_log_row.datum = now()
    change_log_row.status_alt = mitgliedschaft.status_c
    change_log_row.status_neu = 'Regulär &dagger;'
    change_log_row.grund = grund
    
    if mitgliedschaft.status_c == 'Online-Kündigung':
        mitgliedschaft.status_c = 'Regulär'
    
    mitgliedschaft.validierung_notwendig = 0
    mitgliedschaft.kuendigung_druckvorlage = druckvorlage
    if massenlauf == '1':
        mitgliedschaft.kuendigung_verarbeiten = 1
    mitgliedschaft.letzte_bearbeitung_von = 'User'
    mitgliedschaft.save(ignore_permissions=True)
    frappe.db.commit()
    
    # offene Rechnungen der Folgejahre abbrechen (#2321), vor der Erstellung des PDFs,
    # damit die Kündigungsbestätigung keinen Einzahlungsschein einer abgebrochenen Rechnung enthält
    rechnungen = kuendigung_rechnungen_abbrechen(mitgliedschaft.name)
    
    # erstellung Kündigungs PDF
    output = PdfFileWriter()
    output = frappe.get_print("Mitgliedschaft", mitgliedschaft.name, 'Kündigungsbestätigung', as_pdf = True, output = output)
    
    pdf = frappe.utils.pdf.get_file_data_from_writer(output)
    file_name = "Kündigungsbestätigung_{mitgliedschaft}_{datetime}.pdf".format(mitgliedschaft=mitgliedschaft.name, datetime=now().replace(" ", "_"))
    
    _file = frappe.get_doc({
        "doctype": "File",
        "file_name": file_name,
        "folder": "Home/Attachments",
        "is_private": 1,
        "content": pdf,
        "attached_to_doctype": 'Mitgliedschaft',
        "attached_to_name": mitgliedschaft.name
    })
    
    _file.save(ignore_permissions=True)
    
    return rechnungen

# API (eingehend von Service-Platform)
# -----------------------------------------------

# Neuanlage / Update Mitgliedschaft
def mvm_mitglieder(kwargs):
    if 'mitgliedId' in kwargs:
        if kwargs["mitgliedId"] > 0:
            return check_update_vs_neuanlage(kwargs)
        else:
            return raise_xxx(400, 'Bad Request', 'mitgliedId == 0', daten=str(kwargs), error_log_title='400 > mvm_mitglieder')
    else:
        return raise_xxx(400, 'Bad Request', 'mitgliedId missing', daten=str(kwargs), error_log_title='400 > mvm_mitglieder')

# Status Returns
def raise_xxx(code, title, message, daten=None, error_log_title='SP API Error!'):
    frappe.log_error("{0}\n{1}\n{2}\n\n{3}\n\n{4}".format(code, title, message, frappe.utils.get_traceback(), daten or ''), error_log_title)
    frappe.local.response.http_status_code = code
    frappe.local.response.message = message
    return ['{code} {title}'.format(code=code, title=title), {
        "error": {
            "code": code,
            "message": "{message}".format(message=message)
        }
    }]
    
def raise_200(answer='Success'):
    frappe.local.response.http_status_code = 200
    frappe.local.response.message = answer
    return ['200 Success', answer]

# API Funktionshelfer
# -----------------------------------------------
def check_update_vs_neuanlage(kwargs):
    if not frappe.db.exists("Mitgliedschaft", kwargs["mitgliedId"]):
        return mvm_neuanlage(kwargs)
    else:
        mitgliedschaft = frappe.get_doc("Mitgliedschaft", kwargs["mitgliedId"])
        return mvm_update(mitgliedschaft, kwargs)

def check_main_keys(kwargs):
    mandatory_keys = [
        'mitgliedNummer',
        'mitgliedId',
        'sektionCode',
        'typ',
        'status',
        'regionCode',
        'fuerBewirtschaftungGesperrt',
        'erfassungsdatum',
        'eintrittsdatum',
        'austrittsdatum',
        'zuzugsdatum',
        'wegzugsdatum',
        'kuendigungPer',
        'jahrBezahltMitgliedschaft',
        'jahrBezahltHaftpflicht',
        'naechstesJahrGeschuldet',
        'bemerkungen',
        'anzahlZeitungen',
        'zeitungAlsPdf',
        'adressen',
        'sprache',
        'needsValidation',
        'isGeschenkmitgliedschaft',
        'isEinmaligeSchenkung',
        'schenkerHasGeschenkunterlagen',
        'datumBezahltHaftpflicht',
        'onlineHaftpflicht',
        'onlineBetrag',
        'onlinePaymentId',
        'kuendigungsgrund'
    ]
    for key in mandatory_keys:
        if key not in kwargs:
            return raise_xxx(400, 'Bad Request', '{key} missing'.format(key=key), daten=kwargs, error_log_title='400 > check_main_keys')
    if 'Geschenkmitgliedschaft' in kwargs:
        return raise_xxx(400, 'Bad Request', 'Geschenkmitgliedschaft unbekannt', daten=kwargs, error_log_title='400 > check_main_keys')
    else:
        return False

def get_sektion_id(sektion_c):
    sektionen = frappe.db.sql("""SELECT `name` FROM `tabSektion` WHERE `sektion_c` = '{sektion_c}'""".format(sektion_c=sektion_c), as_dict=True)
    if len(sektionen) > 0:
        return sektionen[0].name
    else:
        return False

def get_sprache_abk(language='Deutsch'):
    language = frappe.db.sql("""SELECT `name` FROM `tabLanguage` WHERE `language_name` = '{language}'""".format(language=language), as_list=True)
    if len(language) > 0:
        return language[0][0]
    else:
        return 'de'

def get_status_c(status_c):
    mapper = {
        'Anmeldung': 'Anmeldung',
        'OnlineAnmeldung': 'Online-Anmeldung',
        'OnlineBeitritt': 'Online-Beitritt',
        'OnlineKuendigung': 'Online-Kündigung',
        'Zuzug': 'Zuzug',
        'Regulaer': 'Regulär',
        'Gestorben': 'Gestorben',
        'Kuendigung': 'Kündigung',
        'Wegzug': 'Wegzug',
        'Ausschluss': 'Ausschluss',
        'Inaktiv': 'Inaktiv',
        'InteressentIn': 'Interessent*in'
    }
    if status_c in mapper:
        return mapper[status_c]
    else:
        return False

def get_mitgliedtyp_c(mitgliedtyp_c):
    mapper = {
        'privat': 'Privat',
        'kollektiv': 'Kollektiv',
        'geschaeft': 'Geschäft',
        'Privat': 'Privat',
        'Kollektiv': 'Kollektiv',
        'Geschaeft': 'Geschäft'
    }
    if mitgliedtyp_c.lower() in mapper:
        return mapper[mitgliedtyp_c.lower()]
    else:
        return False

def get_inkl_hv(inkl_hv):
    curr_year = cint(getdate().strftime("%Y"))
    if inkl_hv:
        if cint(inkl_hv) >= curr_year:
            return 1
        else:
            return 0
    else:
        return 0

def check_email(email=None):
    # ~ import re
    # ~ regex = r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
    # ~ if email:
        # ~ if(re.fullmatch(regex, email)):
            # ~ return True
        # ~ else:
            # ~ frappe.log_error("Folgende E-Mail musste entfernt werden: {0}".format(email), 'Fehlerhafte E-Mail')
            # ~ return False
    # ~ else:
        # ~ return False
    if email != 'None':
        return True
    else:
        return False

# API (ausgehend zu Service-Platform)
# -----------------------------------------------

'''
Dieser Code ist mit SP4 obsolet da ERPNext die ID/Nr Vergabe selbständig durchführt.
'''
# Bezug neuer mitgliedId 
# def mvm_neue_mitglieder_nummer(mitgliedschaft):
#     from mvd.mvd.service_plattform.api import neue_mitglieder_nummer
#     sektion_code = get_sektion_code(mitgliedschaft.sektion_id)
#     needsMitgliedNummer = True
#     if mitgliedschaft.status_c in ('Interessent*in', 'Zuzug'):
#         needsMitgliedNummer = False
#     return neue_mitglieder_nummer(sektion_code, needsMitgliedNummer=needsMitgliedNummer)

'''
Dieser Code ist mit SP4 obsolet da ERPNext die ID/Nr Vergabe selbständig durchführt.
'''
# Bezug neuer mitgliedId 
# def mvm_mitglieder_nummer_update(mitgliedId):
#     from mvd.mvd.service_plattform.api import mitglieder_nummer_update
#     return mitglieder_nummer_update(mitgliedId)['mitgliedNummer']

# /API
# -----------------------------------------------

# -----------------------------------------------
# other helpers
# -----------------------------------------------
@frappe.whitelist()
def get_sektions_code(company):
    if company:
        sektion = frappe.db.sql("""SELECT `sektion_id` FROM `tabSektion` WHERE `company` = '{company}' LIMIT 1""".format(company=company), as_dict=True)
        if len(sektion) > 0:
            return str(sektion[0].sektion_id)
        else:
            return '00'
    else:
        return '00'

@frappe.whitelist()
def get_sektionen_zur_auswahl():
    sektionen = frappe.db.sql("""SELECT `name` FROM `tabSektion` WHERE `keine_mitgliedschaftssektion` != 1 ORDER BY `name` ASC""", as_dict=True)
    sektionen_zur_auswahl = ''
    for sektion in sektionen:
        sektionen_zur_auswahl += "\n" + sektion.name
    return sektionen_zur_auswahl

@frappe.whitelist()
def get_pseudo_sektionen_zur_auswahl():
    sektionen = frappe.db.sql("""SELECT `name` FROM `tabSektion` WHERE `pseudo_sektion` = 1 AND `keine_mitgliedschaftssektion` != 1 ORDER BY `name` ASC""", as_dict=True)
    sektionen_zur_auswahl = ''
    for sektion in sektionen:
        sektionen_zur_auswahl += "\n" + sektion.name
    return sektionen_zur_auswahl

@frappe.whitelist()
def sektionswechsel_pseudo_sektion(mitgliedschaft, eintrittsdatum, bezahltes_mitgliedschaftsjahr, zuzug_von, sektion_id, zuzug):
    try:
        mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
        mitgliedschaft.eintrittsdatum = eintrittsdatum
        mitgliedschaft.bezahltes_mitgliedschaftsjahr = cint(bezahltes_mitgliedschaftsjahr)
        mitgliedschaft.zuzug_von = sektion_id
        mitgliedschaft.zuzug = zuzug
        mitgliedschaft.status_c = 'Regulär'
        
        
        # erstelle ggf. neue Rechnung
        mit_rechnung = False
        if mitgliedschaft.bezahltes_mitgliedschaftsjahr < cint(now().split("-")[0]):
            if mitgliedschaft.naechstes_jahr_geschuldet == 1:
                mit_rechnung = create_mitgliedschaftsrechnung(mitgliedschaft.name, jahr=cint(now().split("-")[0]), submit=True, attach_as_pdf=True, druckvorlage=get_druckvorlagen(sektion=mitgliedschaft.sektion_id, dokument='Zuzug mit EZ', mitgliedtyp=mitgliedschaft.mitgliedtyp_c, reduzierte_mitgliedschaft=mitgliedschaft.reduzierte_mitgliedschaft, language=mitgliedschaft.language)['default_druckvorlage'])
        
        if mit_rechnung:
            mitgliedschaft.zuzugs_rechnung = mit_rechnung
        else:
            druckvorlage = frappe.get_doc("Druckvorlage", get_druckvorlagen(sektion=mitgliedschaft.sektion_id, dokument='Zuzug ohne EZ', mitgliedtyp=mitgliedschaft.mitgliedtyp_c, reduzierte_mitgliedschaft=mitgliedschaft.reduzierte_mitgliedschaft, language=mitgliedschaft.language)['default_druckvorlage'])
            _new_korrespondenz = frappe.copy_doc(druckvorlage)
            _new_korrespondenz.doctype = 'Korrespondenz'
            _new_korrespondenz.sektion_id = mitgliedschaft.sektion_id
            _new_korrespondenz.titel = 'Zuzug ohne EZ'
            
            new_korrespondenz = frappe._dict(_new_korrespondenz.as_dict())
            keys_to_remove = [
                'mitgliedtyp_c',
                'validierungsstring',
                'language',
                'reduzierte_mitgliedschaft',
                'dokument',
                'default',
                'deaktiviert',
                'seite_1_qrr',
                'seite_1_qrr_spende_hv',
                'seite_2_qrr',
                'seite_2_qrr_spende_hv',
                'seite_3_qrr',
                'seite_3_qrr_spende_hv',
                'blatt_2_info_mahnung',
                'tipps_mahnung'
            ]
            for key in keys_to_remove:
                try:
                    new_korrespondenz.pop(key)
                except:
                    pass
            
            new_korrespondenz['mv_mitgliedschaft'] = mitgliedschaft.name
            new_korrespondenz['massenlauf'] = 0
            
            new_korrespondenz = frappe.get_doc(new_korrespondenz)
            new_korrespondenz.insert(ignore_permissions=True)
            frappe.db.commit()
            
            mitgliedschaft.zuzug_korrespondenz = new_korrespondenz.name
        
        mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft.name)
        mitgliedschaft.eintrittsdatum = eintrittsdatum
        mitgliedschaft.bezahltes_mitgliedschaftsjahr = cint(bezahltes_mitgliedschaftsjahr)
        mitgliedschaft.zuzug_von = sektion_id
        mitgliedschaft.zuzug = zuzug
        mitgliedschaft.status_c = 'Regulär'
        mitgliedschaft.save(ignore_permissions=True)
        
        return {
                    'status': 200,
                    'new_id': 'pseudo_sektion'
                }
    except Exception as err:
        frappe.log_error("{0}\n---\n{1}".format(err, mitgliedschaft.as_json()), 'sektionswechsel_pseudo_sektion')
        return {
            'status': 500,
            'error': str(err)
        }

@frappe.whitelist()
def create_geschenk_korrespondenz(mitgliedschaft, druckvorlage_inhaber=False, druckvorlage_zahler=False, massenlauf=False):
    mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
    
    druckvorlage = frappe.get_doc("Druckvorlage", druckvorlage_inhaber)
    _new_korrespondenz = frappe.copy_doc(druckvorlage)
    _new_korrespondenz.doctype = 'Korrespondenz'
    _new_korrespondenz.sektion_id = mitgliedschaft.sektion_id
    _new_korrespondenz.titel = 'Geschenkmitgliedschaft Beschenkte*r'
    
    new_korrespondenz = frappe._dict(_new_korrespondenz.as_dict())
    
    keys_to_remove = [
        'mitgliedtyp_c',
        'validierungsstring',
        'language',
        'reduzierte_mitgliedschaft',
        'dokument',
        'default',
        'deaktiviert',
        'seite_1_qrr',
        'seite_1_qrr_spende_hv',
        'seite_2_qrr',
        'seite_2_qrr_spende_hv',
        'seite_3_qrr',
        'seite_3_qrr_spende_hv',
        'blatt_2_info_mahnung',
        'tipps_mahnung',
        'geschenkmitgliedschaft_dok_empfaenger',
        'tipps_geschenkmitgliedschaft'
    ]
    for key in keys_to_remove:
        try:
            new_korrespondenz.pop(key)
        except:
            pass
    
    new_korrespondenz['mv_mitgliedschaft'] = mitgliedschaft.name
    new_korrespondenz['massenlauf'] = 1 if massenlauf else 0
    
    new_korrespondenz = frappe.get_doc(new_korrespondenz)
    new_korrespondenz.insert(ignore_permissions=True)
    frappe.db.commit()
    
    inhaber = new_korrespondenz.name
    zahler = None
    
    if druckvorlage_zahler:
        druckvorlage = frappe.get_doc("Druckvorlage", druckvorlage_zahler)
        _new_korrespondenz = frappe.copy_doc(druckvorlage)
        _new_korrespondenz.doctype = 'Korrespondenz'
        _new_korrespondenz.sektion_id = mitgliedschaft.sektion_id
        _new_korrespondenz.titel = 'Geschenkmitgliedschaft Schenkende*r'
        
        new_korrespondenz = frappe._dict(_new_korrespondenz.as_dict())
        
        keys_to_remove = [
            'mitgliedtyp_c',
            'validierungsstring',
            'language',
            'reduzierte_mitgliedschaft',
            'dokument',
            'default',
            'deaktiviert',
            'seite_1_qrr',
            'seite_1_qrr_spende_hv',
            'seite_2_qrr',
            'seite_2_qrr_spende_hv',
            'seite_3_qrr',
            'seite_3_qrr_spende_hv',
            'blatt_2_info_mahnung',
            'tipps_mahnung',
            'geschenkmitgliedschaft_dok_empfaenger',
            'tipps_geschenkmitgliedschaft'
        ]
        for key in keys_to_remove:
            try:
                new_korrespondenz.pop(key)
            except:
                pass
        
        new_korrespondenz['mv_mitgliedschaft'] = mitgliedschaft.name
        new_korrespondenz['massenlauf'] = 1 if massenlauf else 0
        
        new_korrespondenz = frappe.get_doc(new_korrespondenz)
        new_korrespondenz.geschenk = 1
        new_korrespondenz.insert(ignore_permissions=True)
        frappe.db.commit()
        
        zahler = new_korrespondenz.name
    
    output = PdfFileWriter()
    if druckvorlage_zahler:
        output = frappe.get_print("Korrespondenz", zahler, 'Korrespondenz', as_pdf = True, output = output, ignore_zugferd=True)
    output = frappe.get_print("Korrespondenz", inhaber, 'Korrespondenz', as_pdf = True, output = output, ignore_zugferd=True)
    
    file_name = "Geschenk_Korrespondenz_{datetime}".format(datetime=now().replace(" ", "_"))
    file_name = file_name.split(".")[0]
    file_name = file_name.replace(":", "-")
    file_name = file_name + ".pdf"
    
    filedata = get_file_data_from_writer(output)
    
    _file = frappe.get_doc({
        "doctype": "File",
        "file_name": file_name,
        "folder": "Home/Attachments",
        "is_private": 1,
        "content": filedata,
        "attached_to_doctype": 'Mitgliedschaft',
        "attached_to_name": mitgliedschaft.name
    })
    
    _file.save(ignore_permissions=True)
        
    return {'inhaber': inhaber, 'zahler': zahler}

@frappe.whitelist()
def create_korrespondenz_massenlauf(mitgliedschaften, druckvorlage, titel):
    if isinstance(mitgliedschaften, str):
        mitgliedschaften = json.loads(mitgliedschaften)
    
    for mitgliedschaft in mitgliedschaften:
        create_korrespondenz(mitgliedschaft["name"], titel, druckvorlage, massenlauf=True)
    return

@frappe.whitelist()
def erstelle_todo(owner, mitglied, description=False, datum=False, notify=0):
    todo = frappe.get_doc({
        "doctype":"ToDo",
        "owner": owner,
        "reference_type": "Mitgliedschaft",
        "reference_name": mitglied,
        "description": description or '',
        "priority": "Medium",
        "status": "Open",
        "date": datum or '',
        "assigned_by": frappe.session.user,
        "mv_mitgliedschaft": mitglied
    }).insert(ignore_permissions=True)
    
    # notify
    if cint(notify) == 1:
        from frappe.desk.form.assign_to import notify_assignment
        notify_assignment(todo.assigned_by, todo.owner, todo.reference_type, todo.reference_name, action='ASSIGN',\
                 description=todo.description, notify=notify)
    return

@frappe.whitelist()
def wieder_beitritt(mitgliedschaft):
    alte_mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
    mitgliedschafts_copy = frappe.copy_doc(alte_mitgliedschaft.as_dict())
    
    mitgliedschafts_copy.mitglied_nr = None
    mitgliedschafts_copy.mitglied_id = None
    mitgliedschafts_copy.status_c = 'Anmeldung'
    # Der Eintritt erfolgt erst durch den Zahlungseingang.
    mitgliedschafts_copy.eintrittsdatum = None
    mitgliedschafts_copy.web_login_user_created = 0
    mitgliedschafts_copy.zuzug = None
    mitgliedschafts_copy.zuzug_von = None
    mitgliedschafts_copy.wegzug = None
    mitgliedschafts_copy.wegzug_zu = None
    mitgliedschafts_copy.austritt = None
    mitgliedschafts_copy.kuendigung = None
    mitgliedschafts_copy.bezahltes_mitgliedschaftsjahr = 0
    mitgliedschafts_copy.zahlung_hv = 0
    mitgliedschafts_copy.zahlung_mitgliedschaft = 0
    mitgliedschafts_copy.naechstes_jahr_geschuldet = 1
    mitgliedschafts_copy.datum_hv_zahlung = None
    mitgliedschafts_copy.letzte_bearbeitung_von = 'SP'
    mitgliedschafts_copy.online_haftpflicht = None
    mitgliedschafts_copy.online_gutschrift = None
    mitgliedschafts_copy.online_betrag = None
    mitgliedschafts_copy.datum_online_verbucht = None
    mitgliedschafts_copy.datum_online_gutschrift = None
    mitgliedschafts_copy.online_payment_method = None
    mitgliedschafts_copy.online_payment_id = None
    mitgliedschafts_copy.online_payment_zahlungsfile = None
    mitgliedschafts_copy.anmeldung_mit_ez = 1
    mitgliedschafts_copy.validierung_notwendig = 1
    mitgliedschafts_copy.kuendigung_verarbeiten = 0
    mitgliedschafts_copy.interessent_innenbrief_mit_ez = 0
    mitgliedschafts_copy.zuzug_massendruck = 0
    mitgliedschafts_copy.zuzugs_rechnung = None
    mitgliedschafts_copy.zuzug_korrespondenz = None
    mitgliedschafts_copy.kuendigung_druckvorlage = None
    mitgliedschafts_copy.rg_massendruck_vormerkung = 0
    mitgliedschafts_copy.begruessung_massendruck = 0
    mitgliedschafts_copy.begruessung_via_zahlung = 0
    mitgliedschafts_copy.begruessung_massendruck_dokument = None
    mitgliedschafts_copy.status_change = []
    
    mitgliedschafts_copy.insert(ignore_permissions=True)
    frappe.db.commit()
    
    mitgliedschafts_copy.validierung_notwendig = 0
    mitgliedschafts_copy.save(ignore_permissions=True)
    
    alte_mitgliedschaft.add_comment('Comment', text='Wiedereintritt: Neue Mitgliedschaft als Anmeldung erstellt: {0} ({1}).'.format(mitgliedschafts_copy.mitglied_nr, mitgliedschafts_copy.name))
    mitgliedschafts_copy.add_comment('Comment', text='Wiedereintritt: Neue Mitgliedschaft aus {0} ({1}) erstellt.'.format(alte_mitgliedschaft.mitglied_nr, alte_mitgliedschaft.name))
    
    return mitgliedschafts_copy.name

@frappe.whitelist()
def check_erstelle_rechnung(mitgliedschaft, typ, sektion, jahr=False):
    gratis_case = False
    if not jahr:
        jahr = cint(getdate(today()).strftime("%Y"))
    else:
        jahr = cint(jahr)
    if typ == 'Privat':
        gratis_bis_ende_jahr = frappe.get_value("Sektion", sektion, "gratis_bis_ende_jahr")
        gratis_ab = getdate(getdate(today()).strftime("%Y") + "-" + getdate(gratis_bis_ende_jahr).strftime("%m") + "-" + getdate(gratis_bis_ende_jahr).strftime("%d"))
        if getdate(today()) >= gratis_ab:
            gratis_case = True
    
    if not gratis_case:
        vorhandene_rechnungen = frappe.db.sql("""SELECT
                                                    COUNT(`name`) AS `qty`
                                                FROM `tabSales Invoice`
                                                WHERE `docstatus` = 1
                                                AND `ist_mitgliedschaftsrechnung` = 1
                                                AND `mv_mitgliedschaft` = '{mitgliedschaft}'
                                                AND `mitgliedschafts_jahr` = '{jahr}'""".format(mitgliedschaft=mitgliedschaft, jahr=jahr), as_dict=True)[0].qty
    else:
        vorhandene_rechnungen = 0
    
    if vorhandene_rechnungen < 1:
        return 1
    else:
        return jahr + 1

def create_sp_log(mitgliedschaft, neuanlage, kwargs):
    if neuanlage:
        neuanlage = 1
        update = 0
    else:
        neuanlage = 0
        update = 1
    
    sp_log = frappe.get_doc({
        "doctype":"Service Plattform Log",
        "mv_mitgliedschaft": mitgliedschaft,
        "json": str(kwargs),
        "neuanlage": neuanlage,
        "update": update
    }).insert(ignore_permissions=True)
    
    return

@frappe.whitelist()
def get_returen_dashboard(mitgliedschaft):
    anz_offen = frappe.db.sql("""SELECT COUNT(`name`) AS `qty` FROM `tabRetouren` WHERE `mv_mitgliedschaft` = '{mitgliedschaft}' AND `status` = 'Offen'""".format(mitgliedschaft=mitgliedschaft), as_dict=True)[0].qty
    anz_in_bearbeitung = frappe.db.sql("""SELECT COUNT(`name`) AS `qty` FROM `tabRetouren` WHERE `mv_mitgliedschaft` = '{mitgliedschaft}' AND `status` = 'In Bearbeitung'""".format(mitgliedschaft=mitgliedschaft), as_dict=True)[0].qty
    return {
        'anz_offen': anz_offen,
        'anz_in_bearbeitung': anz_in_bearbeitung
    }

@frappe.whitelist()
def get_beratungen_dashboard(mitgliedschaft):
    offen = frappe.db.sql("""SELECT `name`, `status`, `kontaktperson` FROM `tabBeratung` WHERE `mv_mitgliedschaft` = '{mitgliedschaft}' AND `status` NOT IN ('Closed', 'Zusammengeführt')""".format(mitgliedschaft=mitgliedschaft), as_dict=True)
    termine = []
    anz_offen = 0
    anz_termine = 0
    if len(offen) > 0:
        anz_offen = len(offen)
        for beratung in offen:
            if beratung.status == 'Rückfrage: Termin vereinbaren':
                termine.append('Offen')
                anz_termine += 1
            else:
                termin_dates = frappe.db.sql("""SELECT `von` FROM `tabBeratung Termin` WHERE `parent` = '{beratung}' AND `von` >= CURDATE() ORDER BY `von` ASC""".format(beratung=beratung.name, mitgliedschaft=mitgliedschaft), as_dict=True)
                for termin_date in termin_dates:
                    termine.append("{0} ({1})".format(frappe.utils.get_datetime(termin_date.von).strftime('%d.%m.%Y %H:%M'), beratung.kontaktperson or 'Ohne Berater*in Zuweisung'))
                    anz_termine += 1
        if len(termine) > 1:
            termine = ", nächste Termine: {0}".format(" / ".join(termine))
        elif len(termine) > 0:
            termine = ", nächster Termin: {0}".format(termine[0])
    
    ungelesen_qty = frappe.db.count("Beratung", {'mv_mitgliedschaft': mitgliedschaft, 'ungelesen': 1}) or 0
    return {
        'anz_offen': anz_offen,
        'termine': termine,
        'anz_termine': anz_termine,
        'ungelesen_qty': ungelesen_qty
    }

def get_mandat_filter_fuer_uebersicht(mitgliedschaft):
    # #2206: Vertrauensanwält*innen sehen in der Übersicht nur ihre eigenen Mandate
    from mvd.mvd.doctype.mandat.mandat_permissions import get_va_kontaktpersonen
    filters = {'mv_mitgliedschaft': mitgliedschaft}
    kontaktpersonen = get_va_kontaktpersonen()
    if kontaktpersonen is not None:
        filters['kontaktperson'] = ['in', kontaktpersonen or ['__keine_kontaktperson__']]
    return filters

@frappe.whitelist()
def get_mandat_dashboard(mitgliedschaft):
    # #2205: offen = nicht erledigt (Abgeschlossen, Abgelehnt, Rückzug, Gelöscht, Nicht vergeben)
    from mvd.mvd.doctype.mandat.mandat_status import ERLEDIGT
    anz_offen = frappe.db.sql("""SELECT COUNT(`name`) AS `qty` FROM `tabMandat`
        WHERE `mv_mitgliedschaft` = %(mitgliedschaft)s AND `status` NOT IN %(erledigt)s""",
        {"mitgliedschaft": mitgliedschaft, "erledigt": ERLEDIGT}, as_dict=True)[0].qty

    return anz_offen

@frappe.whitelist()
def get_kuendigungsmail_txt(mitgliedschaft, sektion_id, language):
    if language == 'fr':
        txt_field = 'kuendigungs_bestaetigung_fr'
        subject = 'Résiliation de votre affiliation'
    else:
        txt_field = 'kuendigungs_bestaetigung_de'
        subject = 'Kündigung Ihrer Mitgliedschaft'
    
    txt_raw = frappe.db.get_value("Sektion", sektion_id, txt_field)
    if txt_raw:
        txt = replace_mv_keywords(txt_raw, mitgliedschaft)
    else:
        txt = ''
    email_body = '<div>{0}</div>'.format(txt.replace("\n", "<br>"))
    return {
        'subject': subject,
        'email_body': email_body
    }

@frappe.whitelist()
def erstellung_faktura_kunde(mitgliedschaft):
    mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
    
    # check ob kunde bereits existiert
    existing = frappe.db.sql("""SELECT `name` FROM `tabKunden` WHERE `mv_mitgliedschaft` = '{mitgliedschaft}'""".format(mitgliedschaft=mitgliedschaft.name), as_dict=True)
    if len(existing) > 0:
        return existing[0].name
    
    kunde = frappe.get_doc({
        "doctype":"Kunden",
        "mv_mitgliedschaft": mitgliedschaft.name,
        "sektion_id": "MVD",
        'language': mitgliedschaft.language,
        'kundentyp': mitgliedschaft.kundentyp,
        'anrede': mitgliedschaft.anrede_c,
        'vorname': mitgliedschaft.vorname_1,
        'nachname': mitgliedschaft.nachname_1,
        'firma': mitgliedschaft.firma,
        'zusatz_firma': mitgliedschaft.zusatz_firma,
        'tel_p': mitgliedschaft.tel_p_1,
        'tel_m': mitgliedschaft.tel_m_1,
        'tel_g': mitgliedschaft.tel_g_1,
        'e_mail': mitgliedschaft.e_mail_1,
        'strasse': mitgliedschaft.strasse,
        'zusatz_adresse': mitgliedschaft.zusatz_adresse,
        'nummer': mitgliedschaft.nummer,
        'nummer_zu': mitgliedschaft.nummer_zu,
        'plz': mitgliedschaft.plz,
        'ort': mitgliedschaft.ort,
        'postfach': mitgliedschaft.postfach,
        'land': mitgliedschaft.land,
        'postfach_nummer': mitgliedschaft.postfach_nummer,
        'abweichende_rechnungsadresse': mitgliedschaft.abweichende_rechnungsadresse,
        'rg_zusatz_adresse': mitgliedschaft.rg_zusatz_adresse,
        'rg_strasse': mitgliedschaft.rg_strasse,
        'rg_nummer': mitgliedschaft.rg_nummer,
        'rg_nummer_zu': mitgliedschaft.rg_nummer_zu,
        'rg_postfach': mitgliedschaft.rg_postfach,
        'rg_postfach_nummer': mitgliedschaft.rg_postfach_nummer,
        'rg_plz': mitgliedschaft.rg_plz,
        'rg_ort': mitgliedschaft.rg_ort,
        'rg_land': mitgliedschaft.rg_land
    }).insert(ignore_permissions=True)
    
    return kunde.name

def get_mitglied_id_from_nr(mitglied_nr=None, ignore_inaktiv=False):
    if mitglied_nr:
        if 'MV' in mitglied_nr:
            mitglied_nr_clause = "= '{0}'".format(mitglied_nr)
        else:
            mitglied_nr_clause = "LIKE '%{0}'".format(mitglied_nr)
        
        mitgliedschaften = frappe.db.sql("""SELECT
                                                `name`
                                            FROM `tabMitgliedschaft`
                                            WHERE `mitglied_nr` {0}
                                            AND `status_c` != 'Inaktiv'
                                            ORDER BY `creation` DESC LIMIT 1""".format(mitglied_nr_clause), as_dict=True)
        if len(mitgliedschaften) > 0:
            return mitgliedschaften[0].name
        else:
            if ignore_inaktiv:
                '''
                Da die Website (Quatico) den Inaktiven-Mitgliedschafts-Datensatz benötigt, wird nach einem solchen gesucht falls es keinen aktiven Datensatz gibt.
                Siehe auch Ticket #1104
                '''
                mitgliedschaften = frappe.db.sql("""SELECT
                                                    `name`
                                                FROM `tabMitgliedschaft`
                                                WHERE `mitglied_nr` {0}
                                                ORDER BY `creation` DESC LIMIT 1""".format(mitglied_nr_clause), as_dict=True)
                if len(mitgliedschaften) > 0:
                    return mitgliedschaften[0].name
                else:
                    return None
            else:
                return None
    else:
        return None

def get_last_open_sinv(mitgliedschaft):
    # diese Funktion übergibt die letzte ausstehende Mitgliedschaftsrechnung an das Kündigungsdruckformat
    sinvs = frappe.db.sql("""
                          SELECT `name`
                          FROM `tabSales Invoice`
                          WHERE `ist_mitgliedschaftsrechnung` = 1
                          AND `mv_mitgliedschaft` = '{0}'
                          AND `outstanding_amount` > 0
                          ORDER BY `mitgliedschafts_jahr` ASC
                          LIMIT 1
                          """.format(mitgliedschaft), as_dict=True)
    if len(sinvs) > 0:
        return sinvs[0].name
    else:
        return None
    

def normalize_street(s):
    """
    Normalisiert die Strassennamen. Ist eine Hilfsfunktion von mitgliedschaft_zuweisen.
    """
    if not isinstance(s, str):
        return ""
    s = s.lower().strip()
    # Replace common abbreviations
    replacements = {
        r'\bstr\b': 'strasse', r'\bstr\.\b': 'strasse',
        r'\bch\b': 'chemin', r'\bch\.\b': 'chemin',
        r'\brte\b': 'route', r'\br\.\b': 'route',
        r'\bav\b': 'avenue', r'\bav\.\b': 'avenue',
        r'\bimp\.\b': 'impasse', r'\bbd\b': 'boulevard', r'\bbd\.\b': 'boulevard',
        r'\bpl\b': 'place'
    }
    for pattern, repl in replacements.items():
        s = re.sub(pattern, repl, s)
    # Remove str. in the end
    s = re.sub(r'str\.?(?=\s|$)', 'strasse', s)
    # Remove numbers
    s = re.sub(r'\d+', '', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def mitgliedschaft_zuweisen(**kwargs):
    '''
    Versucht, ein Mitglied einer Mitgliedschaft zuzuordnen, basierend auf den übergebenen Informationen. 
    Die Zuordnung erfolgt stufenweise:  

    1. **Mitglieds-Hash**: eindeutige Identifikation.  
    2. **E-Mail**: exakte Übereinstimmung.  
    3. **Name + PLZ + Strasse**: prüft beide Namenskombinationen und normalisierte Straße.  
       Liefert Name und Sektion-ID, wenn genau eine Übereinstimmung gefunden wird.  
    4. **PLZ allein**: liefert Sektion-ID, wenn nur Postleitzahl vorhanden ist.  

    Input:
        mitglied_hash, email, last_name, first_name, strasse, zip_code (alle optional).  

    Output:
        tuple(Name, Sektion-ID), str(Sektion-ID) oder False bei keiner/mehreren Übereinstimmungen.  
    '''
    try:
        mitglied_hash = kwargs.get("mitglied_hash")
        if mitglied_hash:
            results = frappe.get_all(
                "Mitgliedschaft",
                filters={"mitglied_hash": mitglied_hash, "status_c": ["not in", ["Inaktiv", "Wegzug"]] },
                fields=["name", "sektion_id"]
            )
            if len(results) == 1:
                return results[0]["name"], results[0]["sektion_id"]
        
        email = kwargs.get("email")
        if email:
            email_lower = email.strip().lower()
            results = frappe.db.sql("""
                SELECT name, sektion_id
                FROM `tabMitgliedschaft`
                WHERE LOWER(e_mail_1) = %s
                    AND status_c NOT IN ("Inaktiv", "Wegzug")
            """, email_lower, as_dict=True)
            if len(results) == 1:
                return results[0]["name"], results[0]["sektion_id"]

        last_name = kwargs.get("last_name")
        first_name = kwargs.get("first_name")
        strasse = kwargs.get("strasse")
        zip_code = str(kwargs.get("zip_code")) if kwargs.get("zip_code") else None

        if last_name and first_name and strasse and zip_code:
            strasse_norm = normalize_street(strasse)
            candidates = frappe.get_all(
                "Mitgliedschaft",
                filters={
                    "plz": zip_code
                },
                or_filters=[
                    {"nachname_1": last_name, "vorname_1": first_name},
                    {"nachname_2": last_name, "vorname_2": first_name}
                ],
                fields=["name", "sektion_id", "strasse", 
                        "nachname_1", "vorname_1"]
            )
            matches = []
            for candidate in candidates:
                candidate_str_norm = normalize_street(candidate.get("strasse"))
                if candidate_str_norm == strasse_norm:
                    matches.append((candidate["name"], candidate["sektion_id"]))
            if len(matches) == 1:
                return matches[0]
            
        # Wenn keine eindeutige Mitgliedschaft gefunden wurde, versuche über PLZ
        if zip_code and not first_name and not last_name and not strasse:
            sektion_entry = frappe.get_all("Sektion PLZ Zuordnung",
                filters={"name": zip_code},
                fields=["sektion"]
            )
            if sektion_entry:
                return sektion_entry[0]["sektion"]
            
    except Exception as err:
        frappe.log_error("{0}".format(err), 'mitgliedschaft_zuweisen failed')
        pass

    return False


def format_phone_number(number):
    if not number:
        return number
    # 1. Grundreinigung
    num = number.strip()

    # Nur Ziffern extrahieren für die Logik
    clean_digits = re.sub(r'[^\d]', '', num)

    is_international = False
    if num.startswith('+'):
        is_international = True
    elif clean_digits.startswith('00'):
        is_international = True
        clean_digits = clean_digits[2:] # Die führenden 00 abschneiden für sauberes Formatieren
    elif clean_digits.startswith('41') and len(clean_digits) == 11 and not num.startswith('0'):
        is_international = True

    if is_international:
        # a. Schweizer Nummer (Ländercode 41, 11 Stellen total)
        #    Format: 0041 79 123 45 67
        if clean_digits.startswith('41') and len(clean_digits) == 11:
            return "00{0} {1} {2} {3} {4}".format(
                clean_digits[:2],   # 41
                clean_digits[2:4],  # 79 (Vorwahl ohne 0)
                clean_digits[4:7],  # 123
                clean_digits[7:9],  # 45
                clean_digits[9:11]  # 67
            )
        # b. Jede andere internationale Nummer (Deutschland, Österreich, etc.)
        #    Wir geben "00" + die Ziffern zurück.
        return "00" + clean_digits
    else:
        # Nationale Nummer (Schweiz Standard: 079 123 45 67)
        if len(clean_digits) == 10:
            return "{0} {1} {2} {3}".format(
                clean_digits[:3], 
                clean_digits[3:6], 
                clean_digits[6:8], 
                clean_digits[8:10]
            )

        # Fallback: Einfach die bereinigte Nummer zurückgeben
        return num

def reactivate_web_login(mitgliedschaft):
    old_doc = mitgliedschaft.get_doc_before_save()
    if not old_doc or old_doc.status_c != 'Inaktiv' or mitgliedschaft.status_c != 'Regulär':
        return

    user_id = get_web_login_user(mitgliedschaft.mitglied_nr)
    if not frappe.db.exists("User", user_id):
        # Ein fehlendes Konto wird anschliessend in validate() erstellt
        mitgliedschaft.web_login_user_created = 0
        return

    web_login_user = frappe.get_doc("User", user_id)
    if cint(web_login_user.enabled) != 1:
        web_login_user.enabled = 1
        web_login_user.save(ignore_permissions=True)

def disable_web_login(mitglied_nr):
    if not is_job_already_running("Disable Web-Login ({0})".format(mitglied_nr)):
        args = {
            'mitglied_nr': mitglied_nr
        }
        enqueue("mvd.mvd.doctype.mitgliedschaft.mitgliedschaft._disable_web_login", queue='short', job_name="Disable Web-Login ({0})".format(mitglied_nr), timeout=2500, **args)

def _disable_web_login(mitglied_nr):
    active_members = frappe.db.sql("""SELECT COUNT(`name`) AS `qty` FROM `tabMitgliedschaft` WHERE `mitglied_nr` = '{0}' AND `status_c` NOT IN ('Inaktiv', 'Ausschluss')""".format(mitglied_nr), as_dict=True)[0].qty
    if active_members < 1:
        user_id = get_web_login_user(mitglied_nr)
        if frappe.db.exists("User", user_id):
            frappe.db.set_value("User", user_id, "enabled", 0)

def validate_member_addresses(limit=0, sektion=None):
    if limit == 0:
        limit = frappe.get_value("MVD Settings", "MVD Settings", "adressvalidierung_anzahl")

    four_months_ago = frappe.utils.add_months(frappe.utils.today(), -4)
    if limit != 0:
        filters = {"adressvalidierung_manuell": 0}
        if sektion:
            filters['sektion_id'] = sektion
        members = frappe.get_all("Mitgliedschaft", 
            filters=filters,
            or_filters=[["adressvalidierung_datum", "<", four_months_ago],
                        ["adressvalidierung_datum", "is", "not set"]
                        ],
            fields=[
                "name", "objekt_strasse", "objekt_hausnummer", 
                "objekt_nummer_zu", "objekt_plz", "objekt_ort"
                ],
            order_by="RAND()",
            limit_page_length=limit
        )

        count_success = 0
        count_failed = 0

        for m in members:
            try:
                full_number = "{0}{1}".format(m.objekt_hausnummer or "", m.objekt_nummer_zu or "")
                safe_strasse = str(m.objekt_strasse).replace("'", "''")
                safe_ort = str(m.objekt_ort).replace("'", "''")
                safe_full_number = str(full_number).replace("'", "''")
                sql_result = frappe.db.sql("""SELECT name
                                    FROM `tabAmtliches Gebaeudeverzeichnis`
                                    WHERE plz = '{0}'
                                    AND stn_label = '{1}'
                                    AND adr_number = '{2}'
                                    AND wohnort = '{3}'
                                    LIMIT 1
                                    """.format(m.objekt_plz, safe_strasse, safe_full_number, safe_ort), as_dict=True)
                status = 1 if sql_result else 0
                adr_egaid = sql_result[0].name if sql_result else None

                frappe.db.set_value("Mitgliedschaft", m.name, {
                    "adressvalidierung_datum": frappe.utils.nowdate(),
                    "adressvalidierung_bestanden": status,
                    "adr_egaid": adr_egaid,
                }, update_modified=False)
                
                if sql_result:
                    count_success += 1
                else:
                    count_failed += 1
            except Exception as e:
                frappe.log_error(message=frappe.get_traceback(),  title="Fehler bei Adressvalidierung: {0}".format(m.name))
        frappe.db.commit()
        summary_message = (
            "Adressvalidierung beendet.\n"
            "Geprüft: {0}\n"
            "Erfolgreich (Bestanden): {1}\n"
            "Nicht erfolgreich (Durchgefallen): {2}\n"
        ).format(len(members), count_success, count_failed)

        frappe.log_error(message=summary_message, title="Zusammenfassung: Adressvalidierung")

def validate_address(doc_id=None, doc_type="Mitgliedschaft", doc=None):
    if not doc_id and not doc:
        return {"success": False, "message": "Keine ID übergeben."}

    bfs_nr = None

    if doc_type == "Kunden":
        doc = frappe.db.get_value("Kunden", doc_id, ["strasse", "nummer", "nummer_zu", "plz", "ort"], as_dict=True)
        
        full_number = "{0}{1}".format(doc.nummer or "", doc.nummer_zu or "")
        strasse = str(doc.strasse).replace("'", "''")
        ort = str(doc.ort).replace("'", "''")
        full_number = str(full_number).replace("'", "''")
        sql_result = frappe.db.sql("""SELECT com_fosnr
                               FROM `tabAmtliches Gebaeudeverzeichnis`
                               WHERE plz = '{0}'
                               AND stn_label = '{1}'
                               AND adr_number = '{2}'
                               AND wohnort = '{3}'
                               LIMIT 1
                               """.format(doc.plz, strasse, full_number, ort), as_dict=True)
        if sql_result:
            bfs_nr = sql_result[0].get("com_fosnr")
        if not sql_result:
            return {"success": False, "plz": doc.plz or ""}
    else:
        if not doc:
            doc = frappe.db.get_value("Mitgliedschaft", doc_id, [
                "name", "objekt_strasse", "objekt_hausnummer", "objekt_nummer_zu", 
                "objekt_plz", "objekt_ort", "adressvalidierung_bestanden"
            ], as_dict=True)
            if not doc:
                return {"success": False, "message": "Mitgliedschaft nicht gefunden."}

        full_number = "{0}{1}".format(doc.objekt_hausnummer or "", doc.objekt_nummer_zu or "")
        strasse = str(doc.objekt_strasse).replace("'", "''")
        ort = str(doc.objekt_ort).replace("'", "''")
        full_number = str(full_number).replace("'", "''")
        sql_result = frappe.db.sql("""SELECT name, com_fosnr
                               FROM `tabAmtliches Gebaeudeverzeichnis`
                               WHERE plz = '{0}'
                               AND stn_label = '{1}'
                               AND adr_number = '{2}'
                               AND wohnort = '{3}'
                               LIMIT 1
                               """.format(doc.objekt_plz, strasse, full_number, ort), as_dict=True)
        status = 1 if sql_result else 0
        adr_egaid = sql_result[0].name if sql_result else None
        if sql_result:
            bfs_nr = sql_result[0].get("com_fosnr")
        
        if not doc_id:
            doc.adressvalidierung_datum = frappe.utils.nowdate()
            doc.adressvalidierung_bestanden = status
            doc.adr_egaid = adr_egaid

        elif doc_id:
            try:
                frappe.db.set_value("Mitgliedschaft", doc.name, {
                    "adressvalidierung_datum": frappe.utils.nowdate(),
                    "adressvalidierung_bestanden": status,
                    "adr_egaid": adr_egaid,
                }, update_modified=False)
            except Exception as err:
                frappe.log_error(
                    title="Adressvalidierung Fehler",
                    message="{error}\n\n{traceback}\n\nDie adr_egaid '{adr_egaid}' existiert nicht im Amtlichen Gebaeudeverzeichnis. Mitgliedschaft: {name}".format(error=str(err), traceback=frappe.get_traceback(), adr_egaid=adr_egaid, name=doc.name)
                )
        
        if not status:
                return {"success": False, "plz": doc.objekt_plz or ""}

    if not bfs_nr:
        return {"success": False}
    
    return {"success": True, "bfs_nr": bfs_nr}

@frappe.whitelist()
def get_arbitration_authority_with_validation(doc_id, doc_type="Mitgliedschaft"):
    validation_res = validate_address(doc_id, doc_type)
    
    if not validation_res.get("success"):
        if validation_res.get("message"):
            message = validation_res.get("message")
        else:
            message = 'Die Adresse konnte nicht gegen das amtliche Gebäudeverzeichnis validiert werden. Bitte Angaben prüfen oder über <a href="https://www.mietrecht.ch/schlichtungsbehorden/?plz_city={0}" target="_blank">mietrecht.ch</a> recherchieren.'.format(validation_res.get("plz") or "")
        return {"success": validation_res.get("success"), "message": message}
        
    bfs_nr = validation_res.get("bfs_nr")
    
    # --- EXTERNER API CALL AN MP ---
    api_url = "https://mp.libracore.ch/api/method/mietrechtspraxis.api.get_arbitration_authority_from_bfs"
    try:
        response = requests.get(api_url, params={"bfs_nr": bfs_nr}, timeout=5)
        if response.status_code == 200:
            response_json = response.json()
            aa_data = response_json.get("message") if response_json else None
            
            if aa_data and aa_data.get("aa_address_html"):
                return {"success": True, "aa_address_html": aa_data["aa_address_html"]}
        else:
            return {
                "success": False, 
                "message": "Fehler: mp.libracore.ch antwortete mit Statuscode {0}".format(response.status_code)
            }
            
    except Exception as e:
        return {
            "success": False, 
            "message": "Fehler beim Verbinden mit mp.libracore.ch: {0}".format(str(e))
        }
        
    return {"success": False, "message": 'Die Adresse konnte nicht gegen das amtliche Gebäudeverzeichnis validiert werden. Bitte Angaben prüfen oder über <a href="https://www.mietrecht.ch/schlichtungsbehorden/ubersicht" target="_blank">mietrecht.ch</a> mit PLZ recherchieren.'}