# -*- coding: utf-8 -*-
# Copyright (c) 2023, libracore and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe.utils.data import today, now, getdate, get_datetime, add_to_date
import json
from bs4 import BeautifulSoup
from frappe.utils import cint
from frappe import _
from datetime import datetime
from mvd.mvd.utils import make_api_log
from mvd.mvd.utils.mail_drafts import clean_email
from mvd.mvd.doctype.mitgliedschaft.utils import get_anredekonvention_kunde
from frappe.utils.background_jobs import enqueue
from mvd.mvd.utils.nextcloud import new_beratung as create_nextcloud_beratungs_folder
from mvd.mvd.utils.nextcloud import added_mitglied_to_beratung as move_folder_from_beratung_to_mitglied
from mvd.mvd.utils.nextcloud import changed_mitglied_in_beratung as move_folder_from_mitglied_to_mitglied

class Beratung(Document):
    def validate(self):
        # unsichtbare Zeichen entfernen, bevor die Adresse weiterverwendet wird (email_id, Mitgliedersuche)
        self.raised_by = clean_email(self.raised_by)
        
        # keine Termine wenn weder Mitglied noch Faktura-Kunde, oder wenn Status = 'Nicht-Mitglied-Abgewiesen'
        if len(self.termin) > 0:
            if (not self.mv_mitgliedschaft and not self.faktura_kunde) or self.status == 'Nicht-Mitglied-Abgewiesen':
                frappe.throw("Beratungen, Welche weder für ein Mitglied noch ein Faktura-Kunde erstellt wurden, dürfen keine Termine besitzen.")
        
        # Termin Filter handling
        if len(self.termin) > 0:
            self.hat_termine = 1
        else:
            self.hat_termine = 0
        if len(self.get_assigned_users()) > 0:
            self.zuweisung = 1
        else:
            self.zuweisung = 0
        
        # Beratungskategorien handling
        if not self.beratungskategorie_2:
            self.beratungskategorie_3 = None
        if not self.beratungskategorie:
            self.beratungskategorie_2 = None
        
        # MVBE-HACK
        if self.status == 'Rückfrage: Termin vereinbaren' and ( self.sektion_id == 'MVBE' or self.sektion_id == 'MVLU'):
            if self.kontaktperson and len(self.termin) > 0:
                found_past_termin = False
                for termin in self.termin:
                    if getdate(termin.von) < getdate(now()):
                        found_past_termin = True
                
                if not found_past_termin:
                    self.status = 'Termin vereinbart'
        
        if self.kontaktperson and len(self.termin) > 0:
            if self.status in ('Eingang', 'Open'):
                found_past_termin = False
                for termin in self.termin:
                    if getdate(termin.von) < getdate(now()):
                        found_past_termin = True
                
                if not found_past_termin:
                    self.status = 'Termin vereinbart'
        
        # Statistik handling -> closed date tracker
        if self.status == 'Closed':
            if not self.geschlossen_am:
                self.geschlossen_am = today()
                self.geschlossen_durch = frappe.session.user
        else:
            if self.geschlossen_am:
                self.geschlossen_am = None
                self.geschlossen_durch = None
        
        # bei "Menü > E-Mail" gewährleisten, dass Empfänger von 'raised_by' übernommen wird
        if self.raised_by:
            self.email_id = self.raised_by
        
        # Email Faktura Kunde
        if self.faktura_kunde and not self.email_id:
            kunden_email = frappe.db.get_value("Kunden", self.faktura_kunde, "e_mail")
            if kunden_email:
                self.email_id = kunden_email
        
        # verknüpfung von mitgliedschaft auf basis email (wenn eingangsmailaccount-sektion == mitgliedschafts sektion)
        if self.raised_by and (not self.mv_mitgliedschaft and not self.faktura_kunde):
                mitgliedschaften = frappe.db.sql("""
                                                    SELECT
                                                        `name`,
                                                        `sektion_id`
                                                    FROM `tabMitgliedschaft`
                                                    WHERE
                                                    (`e_mail_1` = '{email}' OR `e_mail_2` = '{email}')
                                                    AND `status_c` = 'Regulär'""".format(email=self.raised_by), as_dict=True)
                
                if len(mitgliedschaften) == 1:
                    if self.sektion_id:
                        if self.sektion_id == mitgliedschaften[0].sektion_id:
                            self.mv_mitgliedschaft = mitgliedschaften[0].name
                            if self.beratungskategorie not in ('202 - Mietzinserhöhung', '203 - Mietzinssenkung', '300 - Nebenkosten'):
                                self.kontaktperson = frappe.db.get_value("Sektion", self.sektion_id, "default_emailberatung_todo_gruppe")
        
        # Titel aktualisierung
        titel = '{0}'.format(self.start_date)
        if self.mv_mitgliedschaft:
            titel += ' {0} {1}'.format(frappe.db.get_value("Mitgliedschaft", self.mv_mitgliedschaft, "vorname_1"), frappe.db.get_value("Mitgliedschaft", self.mv_mitgliedschaft, "nachname_1"))
        elif self.faktura_kunde:
            titel += ' {0} {1}'.format(frappe.db.get_value("Kunden", self.faktura_kunde, "vorname"), frappe.db.get_value("Kunden", self.faktura_kunde, "nachname"))
        elif self.raised_by_name:
            titel += ' {0}'.format(self.raised_by_name)
        elif self.raised_by:
            titel += ' {0}'.format(self.raised_by.split("@")[0])
        if self.beratungskategorie:
            titel += ' {0}'.format(self.beratungskategorie)
        self.titel = titel
        
        if self.mv_mitgliedschaft:
            self.mitgliedname = " ".join((frappe.db.get_value("Mitgliedschaft", self.mv_mitgliedschaft, "vorname_1") or '', frappe.db.get_value("Mitgliedschaft", self.mv_mitgliedschaft, "nachname_1") or ''))
        elif self.faktura_kunde:
            self.mitgliedname = " ".join((frappe.db.get_value("Kunden", self.faktura_kunde, "vorname") or '', frappe.db.get_value("Kunden", self.faktura_kunde, "nachname") or ''))
        
        # check for default_rueckfragen_email_template
        self.check_default_rueckfragen_email_template()
        
        # setzen von naechster_termin für Listenansicht
        self.set_naechster_termin()
        
        # synchron-haltung von kontaktperson in Beratung und in Beratungs-Termin
        self.synchron_kontaktperson()
        
        # Handling des Status
        self.status_handler()

        # Keine Beratung ohne Sektion
        if not self.sektion_id:
            self.set_sektion()
        
        # MVAG Default Text (Antwort)
        if self.sektion_id == 'MVAG':
            self.set_mvag_default_text()
        
        # Setzen von User-Permission auf Basis der Rolle MV_ERB
        if self.kontaktperson and self.mv_mitgliedschaft:
            self.set_mverb_user_permission()
        
        # Markieren wenn mit Mitgliedschaft verknüpft, wird für Berechtigung von MV_ERB benötigt
        if self.mv_mitgliedschaft:
            self.mv_erb_permission = "Write"
        else:
            self.mv_erb_permission = "None"

        # Flag "R3", siehe auch libracore/MVD#1406
        if self.kontaktperson and 'Rechtsberatung Pool' not in self.kontaktperson:
            self.r3 = 1
        else:
            self.r3 = 0
        
        # Synchronisierung der Felder faktura_kunde und mv_kunde
        self.mv_kunde = self.faktura_kunde

        # Touch Mitgliedschaft
        self.touch_mitgliedschaft()
        
        # NextCloud Beratuns-Ordner erstellen oder verschieben
        self.handle_nextcloud_folder()

        # Alle reservierten Termine des aktuellen Users freigeben
        self.release_all_reserved_dates()

        # Markierung dass die zu beratende Person eingetroffen ist entfernen
        self.person_ist_eingetroffen = 0

        # Setze den Typ für MVZH
        if self.sektion_id == 'MVZH':
            TYP_MAPPING = {
                'Privat': 'Wohnen',
                'Einzelperson': 'Wohnen',
                'Geschäft': 'Business',
                'Unternehmen': 'Business'
            }
            
            typ = None 
            if self.mv_mitgliedschaft:
                db_typ = frappe.db.get_value('Mitgliedschaft', self.mv_mitgliedschaft, 'mitgliedtyp_c')
                typ = TYP_MAPPING.get(db_typ)
                
            elif self.mv_kunde:
                db_typ = frappe.db.get_value('Kunden', self.mv_kunde, 'kundentyp')
                typ = TYP_MAPPING.get(db_typ)

            self.typ = typ

    def on_update(self):
        if self.mv_mitgliedschaft:
            args = {
                'mitglied': self.mv_mitgliedschaft
            }
            enqueue("mvd.mvd.doctype.siedlungsfall.siedlungsfall.update_mitglied_in_siedlungsfall", queue='short', job_name='Update {0} in Siedlungsfall'.format(self.mv_mitgliedschaft), timeout=5000, **args)
        self.check_ungelesen_status()

    def handle_nextcloud_folder(self):
        nc_enabled = cint(frappe.db.get_value('Sektion', self.sektion_id, 'nc_enabled')) if self.sektion_id else 0
        if nc_enabled != 1: return

        old_doc = self.get_doc_before_save()
        if not old_doc or not old_doc.sektion_id or self.flags.force_nextcloud_creation:
            # Neue Beratung oder erstmals gesetzte Sektion (z.B. nach Mail-Eingang).
            # Ohne bisherige Sektion wurde noch kein Nextcloud-Ordner angelegt.
            create_nextcloud_beratungs_folder(self)
        elif (not old_doc.mv_mitgliedschaft) and (self.mv_mitgliedschaft):
            # Mitgliedschaft wurde hinzugefügt
            move_folder_from_beratung_to_mitglied(self)
        elif (old_doc.mv_mitgliedschaft) and (self.mv_mitgliedschaft) and (old_doc.mv_mitgliedschaft != self.mv_mitgliedschaft):
            # Mitgliedschaft wurde geändert
            if old_doc.sektion_id == self.sektion_id:
                move_folder_from_mitglied_to_mitglied(self, old_doc.mv_mitgliedschaft, self.mv_mitgliedschaft)
    
    def set_sektion(self):
        '''
        Diese Methode setzt bei Beratungen ohne Sektion die Standardsektion gem. User welcher die Beratung anlegen möchte.
        Besitzt der User keine Standardsektion, wird die Anlage unterbunden.

        Sollte der User "Administrator" sein, so wird die Anlage der Beratung ohne Sektion explizit erlaubt,
        weil ansonsten keine Beratungen via E-Mail-Eingang angelegt werden können.
        In diesem Fall wird die Sektion nachträglich (nach dem erstellen der zugehörigen Kommunikation) der Beratung hinzugefügt.
        Siehe Hook https://git.libracore.io/libracore/MVD/-/blob/master/mvd/hooks.py?ref_type=heads#L127
        '''
        if frappe.session.user != 'Administrator':
            default_sektion = frappe.db.sql("""SELECT `for_value` FROM `tabUser Permission` WHERE `allow` = 'Sektion' AND `user` = '{user}' AND `is_default` = 1""".format(user=frappe.session.user), as_dict=True)
            if len(default_sektion) > 0:
                self.sektion_id = default_sektion[0].for_value
            else:
                frappe.throw("Es wurde keine Standard Sektion für den User {user} gefunden.<br>Ohne Sektion kann keine Beratung angelegt werden.".format(user=frappe.session.user))
    
    def status_handler(self):
        # Prüfung ob Beratung gerade angelegt wird
        if frappe.db.exists("Beratung", self.name):
            # Beratung existiert und wurde verändert
            if len(self.termin) > 0 and self.status not in ('Closed', 'Nicht-Mitglied-Abgewiesen'):
                found_past_termin = False
                for termin in self.termin:
                    if getdate(termin.von) < getdate(now()):
                        found_past_termin = True
                
                if not found_past_termin:
                    # Manuelle Anlage via "Termin erstellen"
                    self.status = 'Termin vereinbart'
            else:
                if self.status not in ('Rückfragen', 'Rückfrage: Termin vereinbaren', 'Closed', 'Nicht-Mitglied-Abgewiesen'):
                    alter_status = frappe.db.get_value("Beratung", self.name, 'status')
                    if alter_status == 'Eingang':
                        if self.kontaktperson and (self.mv_mitgliedschaft or self.faktura_kunde):
                            self.status = 'Open'
                        elif self.beratungskategorie and (self.mv_mitgliedschaft or self.faktura_kunde):
                            self.status = 'Open'
                            # Zuweisung Defaultberater*in
                            self.zuweisung_default_berater_in()
                else:
                    if self.status not in ('Closed', 'Nicht-Mitglied-Abgewiesen'):
                        if self.status == 'Rückfragen' and self.kontaktperson:
                            bisherige_kontaktperson = frappe.db.get_value("Beratung", self.name, 'kontaktperson') or None
                            if not bisherige_kontaktperson:
                                self.status = 'Open'
                        elif self.status == 'Rückfragen' and self.ungelesen == 1 and not self.kontaktperson:
                            self.status = 'Open'
                            self.zuweisung_default_berater_in()
        else:
            # Beratung wird aktuell angelegt
            if self.anlage_durch_web_formular:
                # anlage via web formular
                if self.sektion_id in ['MVBE', 'MVLU', 'MVZH']:
                    if self.status == 'Eingang':
                        if self.sektion_id == 'MVZH' or self.beratungskategorie not in ('202 - Mietzinserhöhung', '203 - Mietzinssenkung', '300 - Nebenkosten'):
                            self.status = 'Open'
                            # Zuweisung Defaultberater*in
                            self.zuweisung_default_berater_in()
            else:
                if self.raised_by:
                    # Anlage via Mail
                    if self.mv_mitgliedschaft or self.faktura_kunde:
                        # Konnte einem Mitglied / Faktura Kunden zugewiesen werden
                        self.status = 'Open'
                        # Zuweisung Defaultberater*in
                        self.zuweisung_default_berater_in()
                    else:
                        # Konnte nicht einem Mitglied / Faktura Kunden zugewiesen werden
                        self.status = 'Eingang'
                    # flag für sync Mail attachements
                    self.anlage_durch_mail_check_attachments = 1
                else:
                    # Anlage manuell
                    self.status = 'Eingang'
                    if len(self.termin) > 0:
                        found_past_termin = False
                        for termin in self.termin:
                            if getdate(termin.von) < getdate(now()):
                                found_past_termin = True
                        
                        if not found_past_termin:
                            # Manuelle Anlage via "Termin erstellen"
                            self.status = 'Termin vereinbart'
    
    def zuweisung_default_berater_in(self):
        if self.sektion_id:
            default_emailberatung_todo_gruppe = frappe.db.get_value("Sektion", self.sektion_id, "default_emailberatung_todo_gruppe")
            if default_emailberatung_todo_gruppe:
                self.kontaktperson = default_emailberatung_todo_gruppe
                    
    def check_default_rueckfragen_email_template(self):
        if self.sektion_id:
            default_rueckfragen_email_template = frappe.db.get_value("Sektion", self.sektion_id, "default_rueckfragen_email_template")
            if self.default_rueckfragen_email_template != default_rueckfragen_email_template:
                self.default_rueckfragen_email_template = default_rueckfragen_email_template
    
    def set_naechster_termin(self):
        if len(self.termin) > 0:
            self.naechster_termin = frappe.utils.get_datetime(self.termin[len(self.termin) - 1].von).strftime('%d.%m.%Y %H:%M')
        else:
            self.naechster_termin = None
    
    def synchron_kontaktperson(self):
        if self.termin and self.termin[-1].abp_referenz:
            # Eine Änderung der Kontaktperson darf die gebuchte Beratungsperson nicht ändern
            termin = self.termin[-1]
            old_doc = self.get_doc_before_save()
            alter_termin = old_doc.termin[-1] if old_doc and old_doc.termin else None
            if not old_doc or (old_doc.kontaktperson == self.kontaktperson and (
                    not alter_termin or alter_termin.name != termin.name or
                    alter_termin.berater_in != termin.berater_in)):
                # Bei einem neuen Termin weiterhin die Kontaktperson übernehmen
                self.kontaktperson = termin.berater_in
            return
        if len(self.termin) > 0:
            if self.kontaktperson != self.termin[len(self.termin) - 1].berater_in:
                kontaktperson_alt = frappe.db.get_value("Beratung", self.name, 'kontaktperson')
                if kontaktperson_alt != self.kontaktperson:
                    self.termin[len(self.termin) - 1].berater_in = self.kontaktperson
                else:
                    self.kontaktperson = self.termin[len(self.termin) - 1].berater_in
    
    def split_beratung(self, split_type, communication_id):
        from copy import deepcopy
        if split_type == '1:1 Kopie':
            replicated_beratung = deepcopy(self)
        elif split_type == 'Neuanlage':
            replicated_beratung = {
                "doctype": "Beratung",
                "mv_mitgliedschaft": self.mv_mitgliedschaft,
                "faktura_kunde": self.faktura_kunde,
                "sektion_id": self.sektion_id,
                "start_date": today()
            }
        else:
            frappe.throw("Fehlender split_type")

        replicated_beratung = frappe.get_doc(replicated_beratung).insert()

        # Replicate linked Communications
        comm_to_split_from = frappe.get_doc("Communication", communication_id)
        communications = frappe.get_all("Communication",
            filters={"reference_doctype": "Beratung",
                "reference_name": comm_to_split_from.reference_name,
                "creation": ('>=', comm_to_split_from.creation)})

        for communication in communications:
            doc = frappe.get_doc("Communication", communication.name)
            doc.reference_name = replicated_beratung.name
            doc.save(ignore_permissions=True)

        # replicate linked attachements
        file_attachments = frappe.db.sql("""SELECT `name` FROM `tabFile` WHERE `attached_to_doctype` = 'Beratung' AND `attached_to_name` = '{docname}'""".format(\
                            docname=self.name), as_dict=True)
        for attachment in file_attachments:
            attachment_copy = frappe.copy_doc(frappe.get_doc("File", attachment.name))
            attachment_copy.attached_to_name = replicated_beratung.name
            try:
                attachment_copy.insert()
            except frappe.DuplicateEntryError:
                # Die File-Validierung hat denselben Anhang bereits am Ziel gefunden.
                # Andere DuplicateEntryErrors (z.B. aus Hooks) weiterreichen.
                if not attachment_copy.get('duplicate_entry'):
                    raise
                frappe.clear_last_message()
            

        frappe.get_doc({
            "doctype": "Comment",
            "comment_type": "Info",
            "reference_doctype": "Beratung",
            "reference_name": replicated_beratung.name,
            "content": " - Beratung gesplittet von <a href='#Form/Beratung/{0}'>{1}</a>".format(self.name, frappe.bold(self.name)),
        }).insert(ignore_permissions=True)
        
        frappe.get_doc({
            "doctype": "Comment",
            "comment_type": "Info",
            "reference_doctype": "Beratung",
            "reference_name": self.name,
            "content": " - Beratung wurde in neue Beratung <a href='#Form/Beratung/{0}'>{1}</a> gesplittet".format(replicated_beratung.name, frappe.bold(replicated_beratung.name)),
        }).insert(ignore_permissions=True)

        return replicated_beratung.name
    
    def replace_table_as_p(self):
        soup = BeautifulSoup(self.notiz, 'lxml')
        tables = soup.find_all("table")

        for table in tables:
            tds = table.find_all("td")
            div_tag = soup.new_tag("div")

            for td in tds:
                p_tag = soup.new_tag("p")
                p_tag.string = td.get_text()
                div_tag.append(p_tag)
                div_tag.append(soup.new_tag("br"))
            
            table.replace_with(div_tag)
        
        self.notiz = soup.prettify()
        self.save()
        
        return
    
    def set_mvag_default_text(self):
        if not self.antwort:
            self.antwort = """
                <div>
                    <div>Erfolglose Kontaktaufnahme:<br><br></div>
                    <div>Erfolgreiche Kontaktaufnahme:<br><br></div>
                    <div>Notizen Rechtsberatung zum Fall:<br><br></div>
                </div>
            """
    
    def set_mverb_user_permission(self):
        if self.mv_mitgliedschaft:
            kontaktperson = frappe.get_doc("Termin Kontaktperson", self.kontaktperson)
            for _user in kontaktperson.user:
                user = _user.user
                user_roles = frappe.get_roles(user)
                if "MV_ERB" in user_roles and "System Manager" not in user_roles:
                    # Create User-Permission for Mitglied, but not for Faktura Kunde
                    if not frappe.db.exists("User Permission", {"user": user, "for_value": self.mv_mitgliedschaft}):
                        new_permission = frappe.get_doc({
                            'doctype': 'User Permission',
                            'user': user,
                            'apply_to_all_doctypes': 1,
                            'for_value': self.mv_mitgliedschaft,
                            'allow': 'Mitgliedschaft'
                        }).insert(ignore_permissions=True)
    
    def touch_mitgliedschaft(self):
        if self.mv_mitgliedschaft:
            frappe.db.set_value(
                "Mitgliedschaft",
                self.mv_mitgliedschaft,
                "modified",
                now(),
                update_modified=False
            )
    
    def release_all_reserved_dates(self):
        reserved_dates = frappe.db.sql("""SELECT `name` FROM `tabAPB Zuweisung` WHERE `reserved_by` = '{0}'""".format(frappe.session.user), as_dict=True)
        for reserved_date in reserved_dates:
            frappe.db.set_value("APB Zuweisung", reserved_date.name, {'reserved': 0, 'reserved_by': None})

    def check_ungelesen_status(self):
        old_doc = self.get_doc_before_save()
        if old_doc and cint(old_doc.ungelesen) == 1 and cint(self.ungelesen) == 0:
            user_name = frappe.utils.get_fullname(frappe.session.user) or frappe.session.user
            frappe.get_doc({
                "doctype": "Comment",
                "comment_type": "Info",
                "reference_doctype": "Beratung",
                "reference_name": self.name,
                "content": " - E-Mail als gelesen markiert durch {0} ({1})".format(frappe.bold(user_name), frappe.session.user)
            }).insert(ignore_permissions=True)

@frappe.whitelist()
def verknuepfen(beratung, verknuepfung):
    multiselect_1 = frappe.get_doc({
        'doctype': 'Beratung Multiselect',
        'parentfield': 'verknuepfungen',
        'parenttype': 'Beratung',
        'parent': beratung,
        'beratung': verknuepfung
    }).insert()
    
    multiselect_2 = frappe.get_doc({
        'doctype': 'Beratung Multiselect',
        'parentfield': 'verknuepfungen',
        'parenttype': 'Beratung',
        'parent': verknuepfung,
        'beratung': beratung
    }).insert()

@frappe.whitelist()
def verknuepfung_entfernen(beratung, verknuepfung):
    multiselects_1 = frappe.db.sql("""SELECT
                                        `name`
                                    FROM `tabBeratung Multiselect`
                                    WHERE `parentfield` = 'verknuepfungen'
                                    AND `parenttype` = 'Beratung'
                                    AND `parent` = '{beratung}'
                                    AND `beratung` = '{verknuepfung}'""".format(beratung=beratung, verknuepfung=verknuepfung), as_dict=True)
    for multiselect in multiselects_1:
        m = frappe.get_doc("Beratung Multiselect", multiselect.name)
        m.delete()
    
    multiselects_2 = frappe.db.sql("""SELECT
                                        `name`
                                    FROM `tabBeratung Multiselect`
                                    WHERE `parentfield` = 'verknuepfungen'
                                    AND `parenttype` = 'Beratung'
                                    AND `parent` = '{verknuepfung}'
                                    AND `beratung` = '{beratung}'""".format(beratung=beratung, verknuepfung=verknuepfung), as_dict=True)
    for multiselect in multiselects_2:
        m = frappe.get_doc("Beratung Multiselect", multiselect.name)
        m.delete()

@frappe.whitelist()
def get_verknuepfungsuebersicht(beratung):
    verknuepfungen_zu = frappe.db.sql("""SELECT
                                            *
                                        FROM `tabBeratung`
                                        WHERE `name` IN (
                                            SELECT `beratung`
                                            FROM `tabBeratung Multiselect`
                                            WHERE `parent` = '{beratung}'
                                        )""".format(beratung=beratung), as_dict=True)
    verknuepfungen_von = frappe.db.sql("""SELECT
                                            *
                                        FROM `tabBeratung`
                                        WHERE `name` IN (
                                            SELECT `parent`
                                            FROM `tabBeratung Multiselect`
                                            WHERE `beratung` = '{beratung}'
                                        )
                                        AND `name` NOT IN (
                                            SELECT `beratung`
                                            FROM `tabBeratung Multiselect`
                                            WHERE `parent` = '{beratung}'
                                        )""".format(beratung=beratung), as_dict=True)
    if len(verknuepfungen_zu) > 0 or len(verknuepfungen_von) > 0:
        table = """<table style="width: 100%;">
                        <thead>
                            <tr>
                                <th>Datum</th>
                                <th>Priorität</th>
                                <th>Status</th>
                                <th>Kontaktperson</th>
                                <th>Beratungskategorie</th>
                                <th>Verkn. öffnen</th>
                                <th>Verkn. aufheben</th>
                            </tr>
                        </thead>
                        <tbody>"""
        
        for verknuepfung in verknuepfungen_zu:
            table += """<tr>
                            <td>{0}</td>
                            <td>{1}</td>
                            <td>{2}</td>
                            <td>{3}</td>
                            <td>{4}</td>
                            <td style="text-align: center;"><i class="fa fa-external-link verknuepfung_jump" data-jump="{5}" style="cursor: pointer;"></i></td>
                            <td style="text-align: center;"><i class="fa fa-trash verknuepfung_trash" data-remove="{5}" style="cursor: pointer;"></i></td>
                        </tr>""".format(frappe.utils.get_datetime(verknuepfung.start_date).strftime('%d.%m.%Y'), \
                                        verknuepfung.beratung_prio or '-', verknuepfung.status, verknuepfung.kontaktperson or '-', verknuepfung.beratungskategorie or '-', verknuepfung.name)
        for verknuepfung in verknuepfungen_von:
            table += """<tr>
                            <td>{0}</td>
                            <td>{1}</td>
                            <td>{2}</td>
                            <td>{3}</td>
                            <td>{4}</td>
                            <td style="text-align: center;"><i class="fa fa-external-link verknuepfung_jump" data-jump="{5}" style="cursor: pointer;"></i></td>
                            <td style="text-align: center;"><i class="fa fa-trash verknuepfung_trash" data-remove="{5}" style="cursor: pointer;"></i></td>
                        </tr>""".format(frappe.utils.get_datetime(verknuepfung.start_date).strftime('%d.%m.%Y'), \
                                        verknuepfung.beratung_prio or '-', verknuepfung.status, verknuepfung.kontaktperson or '-', verknuepfung.beratungskategorie or '-', verknuepfung.name)
        
        table += """</tbody>
                    </table>"""
    else:
        table = """<p>Keine Verknüpfungen vorhanden</p>"""
    
    slaves = frappe.db.sql("""SELECT `name` FROM `tabBeratung` WHERE `master` = '{beratung}'""".format(beratung=beratung), as_dict=True)
    if len(slaves) > 0:
        table += """<table style="width: 100%;">
                        <thead>
                            <tr>
                                <th>Zusammengeführt mit</th>
                                <th>Verkn. öffnen</th>
                            </tr>
                        </thead>
                        <tbody>"""
        for slave in slaves:
            table += """
                        <tr>
                            <td>{beratung}</td>
                            <td style="text-align: center;"><i class="fa fa-external-link verknuepfung_jump" data-jump="{beratung}" style="cursor: pointer;"></i></td>
                        </tr>""".format(beratung=slave.name)
        table += """</tbody>
                    </table>"""
    
    if frappe.db.get_value("Beratung", beratung, 'mv_mitgliedschaft'):
        anzahl_beratungen_zu_mitglied = frappe.db.count('Beratung', {'mv_mitgliedschaft': frappe.db.get_value("Beratung", beratung, 'mv_mitgliedschaft')}) or 0
        table += """<br><p id="route_to_list_view" style="cursor: pointer;"><b>Anzahl Beratungen dieser Mitgliedschaft: {0}</b></p>""".format(anzahl_beratungen_zu_mitglied)

    if frappe.db.get_value("Beratung", beratung, 'faktura_kunde'):
        anzahl_beratungen_zu_faktura_kunde = frappe.db.count('Beratung', {'faktura_kunde': frappe.db.get_value("Beratung", beratung, 'faktura_kunde')}) or 0
        table += """<br><p id="route_to_list_view_fak" style="cursor: pointer;"><b>Anzahl Beratungen dieses Faktura Kunden: {0}</b></p>""".format(anzahl_beratungen_zu_faktura_kunde)
    
    return table

@frappe.whitelist()
def new_todo(beratung, kontaktperson):
    kp = frappe.get_doc("Termin Kontaktperson", kontaktperson)
    for user in kp.user:
        frappe.get_doc({
            'doctype': 'ToDo',
            'description': 'Zuweisung für Beratung {0}'.format(beratung),
            'reference_type': 'Beratung',
            'reference_name': beratung,
            'assigned_by': frappe.session.user or 'Administrator',
            'owner': user.user
        }).insert(ignore_permissions=True)
    frappe.db.set_value("Beratung", beratung, 'create_todo', 0, update_modified=False)
    frappe.db.commit()

# SP API Endpunkt: Abfrage Dokumente
def _get_beratungs_dokument(beratungs_dokument):
    if 'beratungs_dokument_id' in beratungs_dokument:
        if frappe.db.exists("File", beratungs_dokument["beratungs_dokument_id"]):
            # File zurück senden
            file_doc = frappe.get_doc("File", beratungs_dokument["beratungs_dokument_id"])
            filecontent = file_doc.get_content()
            file_name = frappe.db.get_value("File", beratungs_dokument["beratungs_dokument_id"], 'file_name')
            make_api_log(status_code=200, method='get_beratungs_dokument', request_direction='Incoming', info_typ='Info', request_body=json.dumps(beratungs_dokument, indent=4, ensure_ascii=False))
            return {
                'filecontent': filecontent,
                'type': str(file_name.split(".")[len(file_name.split(".")) - 1]),
                'name': file_name
            }
            
        else:
            make_api_log(status_code=400, method='get_beratungs_dokument', request_direction='Incoming', info_typ='Error', request_body=json.dumps(beratungs_dokument, indent=4, ensure_ascii=False), error='Bad Request: file not found')
            return raise_xxx(400, 'Bad Request', 'file not found', error_log_title='400 > _get_beratungs_dokument')
    else:
        make_api_log(status_code=400, method='get_beratungs_dokument', request_direction='Incoming', info_typ='Error', request_body=json.dumps(beratungs_dokument, indent=4, ensure_ascii=False), error='Bad Request: beratungs_dokument missing')
        return raise_xxx(400, 'Bad Request', 'beratungs_dokument missing', error_log_title='400 > _get_beratungs_dokument')

# Status Returns
def raise_xxx(code, title, message, error_log_title='SP API Error!'):
    frappe.log_error("{0}\n{1}\n{2}\n\n{3}".format(code, title, message, frappe.utils.get_traceback()), error_log_title)
    frappe.local.response.http_status_code = code
    frappe.local.response.message = message
    return ['{code} {title}'.format(code=code, title=title), {
        "error": {
            "code": code,
            "message": "{message}".format(message=message)
        }
    }]

def _should_create_new_beratung_from_mail(beratung):
    """
        Diese Methode prüft, ob eine eingehende Mail auf eine geschlossene Beratung eine neue Beratung erzeugen soll
    """

    if beratung.status != 'Closed':
        return False

    if not beratung.sektion_id:
        return False

    if not beratung.geschlossen_am:
        return False

    # Prüfung ob Feature deaktiviert
    if cint(frappe.db.get_value(
        "Sektion",
        beratung.sektion_id,
        "enable_new_beratung_from_mail_after_days"
    )) != 1:
        return False

    create_after_days = cint(frappe.db.get_value(
        "Sektion",
        beratung.sektion_id,
        "create_new_beratung_from_mail_after_days"
    ))

    if create_after_days < 0:
        return False

    geschlossen_am = getdate(beratung.geschlossen_am)
    heute = getdate(today())

    closed_days = (heute - geschlossen_am).days

    return closed_days >= create_after_days


def _get_mail_eingangsdatum(communication):
    """
        Liefert das Eingangsdatum einer eingehenden E-Mail (Date-Header der Mail,
        gespeichert in Communication.communication_date) fuer das Beratungs-Feld
        start_date ("Eingang/Eroeffnung Fall").

        Ohne diese Ableitung wuerde start_date auf dem Default "Today" stehen,
        also auf dem Zeitpunkt des Postfach-Abrufs statt auf dem tatsaechlichen
        Eingang der Mail (relevant bei Abruf ueber Mitternacht sowie beim
        Nachziehen aelterer Mails).

        Fallback auf heute, falls die Mail kein (brauchbares) Datum mitbringt.
    """

    if communication.communication_date:
        return getdate(communication.communication_date)

    return getdate(today())


def _create_beratung_from_communication(communication, old_beratung):
    """
        Erstellt aus einer eingehenden Communication eine neue Beratung
    """

    sektion_id = None

    if communication.email_account:
        sektion_id = frappe.db.get_value(
            "Email Account",
            communication.email_account,
            "sektion_id"
        )

    # Fallback:
    # Bei einer Antwort auf eine alte Beratung; dieselbe Sektion verwenden
    if not sektion_id:
        sektion_id = old_beratung.sektion_id

    new_beratung = frappe.get_doc({
        "doctype": "Beratung",
        "sektion_id": sektion_id,
        "start_date": _get_mail_eingangsdatum(communication),
        "raised_by": communication.sender,
        "raised_by_name": communication.sender_full_name,
        "notiz": communication.content,
        "mv_mitgliedschaft": old_beratung.mv_mitgliedschaft
    })

    new_beratung.insert(ignore_permissions=True)

    return new_beratung


def _relink_communication_to_beratung(communication, beratung):
    """
        Hängt die bereits angelegte eingehende Communication von der alten
        auf die neu angelegte Beratung um.

        Es wird absichtlich direkt in der DB aktualisiert, damit durch ein
        communication.save() nicht erneut Hooks ausgelöst werden.
    """

    frappe.db.set_value(
        "Communication",
        communication.name,
        {
            "reference_doctype": "Beratung",
            "reference_name": beratung.name
        },
        update_modified=False
    )

    communication.reference_doctype = "Beratung"
    communication.reference_name = beratung.name


def _add_mail_split_comments(old_beratung, new_beratung):
    frappe.get_doc({
        "doctype": "Comment",
        "comment_type": "Info",
        "reference_doctype": "Beratung",
        "reference_name": old_beratung.name,
        "content": "Aufgrund einer neuen E-Mail wurde automatisch die neue Beratung <a href='#Form/Beratung/{0}'>{1}</a> erstellt".format(new_beratung.name, frappe.bold(new_beratung.name)),
    }).insert(ignore_permissions=True)

    frappe.get_doc({
        "doctype": "Comment",
        "comment_type": "Info",
        "reference_doctype": "Beratung",
        "reference_name": new_beratung.name,
        "content": "Diese Beratung wurde aufgrund einer neuen E-Mail zur geschlossenen Beratung <a href='#Form/Beratung/{0}'>{1}</a> automatisch erstellt".format(old_beratung.name, frappe.bold(old_beratung.name)),
    }).insert(ignore_permissions=True)


def check_communication(self, event):
    communication = self
    if communication.sent_or_received == 'Received':
        if communication.reference_doctype == 'Beratung':
            beratung = frappe.get_doc("Beratung", communication.reference_name)

            if _should_create_new_beratung_from_mail(beratung):
                new_beratung = _create_beratung_from_communication(
                    communication=communication,
                    old_beratung=beratung
                )

                _relink_communication_to_beratung(
                    communication=communication,
                    beratung=new_beratung
                )

                _add_mail_split_comments(
                    old_beratung=beratung,
                    new_beratung=new_beratung
                )

                return
            
            if frappe.db.count(
                "Communication",
                {
                    'reference_doctype': 'Beratung',
                    'reference_name': communication.reference_name
                }
            ) < 2:

                time_stamp_communication = add_to_date(
                    get_datetime(communication.creation),
                    minutes=-1,
                    as_datetime=True
                )

                time_stamp_beratung = get_datetime(beratung.creation)

                if time_stamp_communication < time_stamp_beratung:
                    # Die Beratung wurde durch diese Mail (Email Account ->
                    # "Anhaengen an" = Beratung) automatisch erzeugt. Frappe
                    # setzt dabei kein Datum, womit start_date auf dem Default
                    # "Today" (= Abrufzeitpunkt) steht. Hier wird stattdessen
                    # das Eingangsdatum der Mail uebernommen.
                    eingangsdatum = _get_mail_eingangsdatum(communication)
                    if getdate(beratung.start_date) != eingangsdatum:
                        beratung.start_date = eingangsdatum

                    if not beratung.notiz:
                        beratung.notiz = communication.content

                    if not beratung.sektion_id:
                        beratung.sektion_id = frappe.db.get_value(
                            "Email Account",
                            communication.email_account,
                            'sektion_id'
                        )

                    if not beratung.raised_by_name:
                        beratung.raised_by_name = communication.sender_full_name

                    if not beratung.raised_by:
                        beratung.raised_by = communication.sender

                    beratung.save()

                else:
                    beratung.ungelesen = 1
                    beratung.save()

            else:
                beratung.ungelesen = 1
                beratung.save()

        elif communication.reference_doctype == 'Issue':

            #1212
            issue = frappe.get_doc(
                "Issue",
                communication.reference_name
            )

            issue.ungelesene_email = 1
            issue.save()

@frappe.whitelist()
def uebernahme(beratung, user=None):
    # user wird bewusst ignoriert (#2198): es darf nur die eigene Kontaktperson ermittelt werden
    user = frappe.session.user
    kontaktpersonen = frappe.db.sql("""
                                        SELECT
                                            kp.`name`
                                        FROM `tabTermin Kontaktperson` kp
                                        JOIN `tabTermin Kontaktperson Multi User` mu
                                            ON mu.`parent` = kp.`name`
                                            AND mu.`idx` = 1
                                        WHERE mu.`user` = %(user)s
                                        AND NOT EXISTS (
                                            SELECT 1
                                            FROM `tabTermin Kontaktperson Multi User` x
                                            WHERE x.`parent` = kp.`name`
                                            AND x.`user` != %(user)s
                                        )
                                        ORDER BY kp.`ist_vertrauensanwaeltin` DESC, kp.`name`
                                    """, {'user': user}, as_dict=True)
    # VA bevorzugt; nur Kontaktpersonen, die der User selbst lesen darf (sonst sperrt er sich aus dem Mandat aus)
    for kp in kontaktpersonen:
        if frappe.has_permission("Termin Kontaktperson", "read", doc=kp.name):
            return kp.name
    return False

@frappe.whitelist()
def merge(slave, master):
    slave_doc = frappe.get_doc("Beratung", slave)
    master_doc = frappe.get_doc("Beratung", master)
    
    if master_doc.notiz:
        master_doc.notiz += "<br><h3>Anfrage aus der zusammengeführten Beratung</h3><br>" + str(slave_doc.notiz)
    else:
        master_doc.notiz = "<h3>Anfrage aus der zusammengeführten Beratung</h3><br>" + str(slave_doc.notiz)
    
    if master_doc.antwort:
        master_doc.antwort += "<br><h3>Antwort aus der zusammengeführten Beratung</h3><br>" + str(slave_doc.antwort)
    else:
        master_doc.antwort = "<br><h3>Antwort aus der zusammengeführten Beratung</h3><br>" + str(slave_doc.antwort)
    
    master_doc.save()
    
    frappe.db.set_value("Beratung", slave_doc.name, "master", master_doc.name)
    frappe.db.set_value("Beratung", slave_doc.name, "status", 'Zusammengeführt')
    
    # relink files
    beratungs_files = frappe.db.sql("""SELECT `name` FROM `tabFile` WHERE `attached_to_name` = '{0}'""".format(slave_doc.name), as_dict=True)
    if len(beratungs_files) > 0:
        for beratung_file in beratungs_files:
            frappe.db.set_value("File", beratung_file.name, "attached_to_name", master_doc.name)
    
    # Info in Audit-Trail
    frappe.get_doc({
        "doctype": "Comment",
        "comment_type": "Info",
        "reference_doctype": "Beratung",
        "reference_name": master,
        "content": " - Die Beratung <a href='#Form/Beratung/{0}'>{1}</a> wurde mit dieser zusammengeführt".format(slave, frappe.bold(slave)),
    }).insert(ignore_permissions=True)
    
    master_doc.save()
    
    return

@frappe.whitelist()
def set_protection(beratung):
    if frappe.db.exists("Beratung", beratung):
        if not frappe.db.get_value("Beratung", beratung, 'gesperrt_am'):
            now_date_time = now().split(".")[0]
            frappe.db.set_value("Beratung", beratung, 'gesperrt_von', frappe.session.user, update_modified=False)
            frappe.db.set_value("Beratung", beratung, 'gesperrt_am', now_date_time, update_modified=False)
            frappe.db.commit()

@frappe.whitelist()
def clear_protection(beratung, force=False):
    if frappe.db.get_value("Beratung", beratung, 'gesperrt_von') == frappe.session.user or force:
        frappe.db.set_value("Beratung", beratung, 'gesperrt_von', None, update_modified=False)
        frappe.db.set_value("Beratung", beratung, 'gesperrt_am', None, update_modified=False)
        frappe.db.commit()
    
    if force:
        frappe.get_doc("Beratung", beratung).add_comment('Submitted', 'Hat manuell die aktive Beratungssperre aufgehoben')
        return

@frappe.whitelist()
def get_beratungsorte(sektion, kontakt=None):
    if not kontakt:
        orte = frappe.db.sql("""SELECT `name` AS `ort_def` FROM `tabBeratungsort` WHERE `sektion_id` = '{sektion}' ORDER BY `ort` ASC""".format(sektion=sektion), as_dict=True)
    else:
        orte = frappe.db.sql("""SELECT DISTINCT `ort` AS `ort_def` FROM `tabArbeitsplan Standardzeit` WHERE `parent` = '{kontakt}' ORDER BY `ort` ASC""".format(kontakt=kontakt), as_dict=True)
    
    ort_list = []
    for ort in orte:
        ort_list.append(ort.ort_def)
    ort_string = "\n".join(ort_list)
    return {
        'ort_string': ort_string,
        'default': orte[0].ort_def if len(orte) > 0 else '',
        'default_termindauer': frappe.db.get_value("Sektion", sektion, 'default_termindauer') or 45
    }

@frappe.whitelist()
def anz_beratungen_ohne_termine(mv_mitgliedschaft):
    return int(frappe.db.count('Beratung', {'mv_mitgliedschaft': mv_mitgliedschaft, 'hat_termine': 0}))

# die nachfolgende Methode erstellt ggf. eine Beratung und n zugehörige Termin(e) aus einer Mitgliedschaft heraus
@frappe.whitelist()
def create_neue_beratung(termin_block_data, art, ort, berater_in, telefonnummer, notiz, wunsch_berater_in=None, mitgliedschaft=None, faktura_kunde=None, beratung=None, beratung_only=False, fachskill=None, sprache=None):
    if cint(beratung_only) !=1:
        if not mitgliedschaft and not faktura_kunde:
            frappe.throw("Key Mitgliedschaft oder Faktura Kunde missing.")
        
        # Ermittle sektion_id basierend auf Mitgliedschaft oder Kunde
        if mitgliedschaft:
            sektion_id = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, 'sektion_id')
        else:
            sektion_id = frappe.db.get_value("Kunden", faktura_kunde, 'sektion_id')
        
        termin_block_data = json.loads(termin_block_data)
        # Den aktuellen Slot mit der ursprünglichen Auswahl abgleichen (#2168)
        slot_berater_in, slot_orte = get_berater_in_und_orte_aus_slots(termin_block_data, sperren=True)
        if berater_in != slot_berater_in:
            frappe.throw("Die Berater*in des gewählten Termins wurde in der Zwischenzeit im Arbeitsplan geändert. Bitte wählen Sie die Termine erneut aus.")
        berater_in = slot_berater_in
        if not beratung:
            # erstelle neue Beratung
            beratung = frappe.get_doc({
                "doctype": "Beratung",
                "sektion_id": sektion_id,
                "mv_mitgliedschaft": mitgliedschaft,
                "faktura_kunde": faktura_kunde,
                "kontaktperson": berater_in,
                "notiz": "Terminnotiz:<br>{0}".format(notiz),
                "beratungskanal": "Telefon" if art == 'telefonisch' else art
            })
            beratung.insert()
            for termin in termin_block_data:
                row = beratung.append('termin', {})
                row.von = "{0} {1}".format(termin['date'], termin['von'])
                row.bis = "{0} {1}".format(termin['date'], termin['bis'])
                row.art = art
                row.ort = slot_orte[termin['referenz']]
                row.berater_in = berater_in
                row.telefonnummer = telefonnummer
                row.abp_referenz = termin['referenz']
                row.notiz = notiz
                row.wunsch_berater_in = wunsch_berater_in.replace("({0})".format(sektion_id), "") if wunsch_berater_in else ''
                row.fachskill = ", ".join(item["fachskill"] for item in json.loads(fachskill or "[]"))
                row.language = sprache
                row.beratungstyp = termin['beratungstyp']
            
            beratung.save()
        else:
            # füge Termin zu bestehenden Beratung hinzu
            beratung = frappe.get_doc("Beratung", beratung)
            for termin in termin_block_data:
                row = beratung.append('termin', {})
                row.von = "{0} {1}".format(termin['date'], termin['von'])
                row.bis = "{0} {1}".format(termin['date'], termin['bis'])
                row.art = art
                row.ort = slot_orte[termin['referenz']]
                row.berater_in = berater_in
                row.telefonnummer = telefonnummer
                row.abp_referenz = termin['referenz']
                row.notiz = notiz
                row.wunsch_berater_in = wunsch_berater_in.replace("({0})".format(sektion_id), "") if wunsch_berater_in else ''
                row.fachskill = ", ".join(item["fachskill"] for item in json.loads(fachskill or "[]"))
                row.language = sprache
                row.beratungstyp = termin['beratungstyp']
            
            beratung.beratungskanal = "Telefon" if art == 'telefonisch' else art
            beratung.save()
        
        return beratung.name
    else:
        # Ermittle sektion_id basierend auf Mitgliedschaft oder Kunde
        if mitgliedschaft:
            sektion_id = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, 'sektion_id')
        elif faktura_kunde:
            sektion_id = frappe.db.get_value("Kunden", faktura_kunde, 'sektion_id')
        else:
            sektion_id = None
        
        # erstelle neue Beratung
        beratung = frappe.get_doc({
            "doctype": "Beratung",
            "sektion_id": sektion_id,
            "mv_mitgliedschaft": mitgliedschaft,
            "faktura_kunde": faktura_kunde
        })
        beratung.insert()
        return beratung.name

@frappe.whitelist()
def remove_comments(comments):
    comments = json.loads(comments)
    for comment in comments:
        frappe.db.sql("""DELETE FROM `tabComment` WHERE `name` = '{c_name}'""".format(c_name=comment), as_list=True)
    return True

def sync_mail_attachements(file_record, event):
    communication_belongs_to_beratung = False
    if file_record.attached_to_doctype == 'Communication':
        communication = file_record.attached_to_name
        if frappe.db.get_value("Communication", communication, 'sent_or_received') == 'Received':
            if frappe.db.get_value("Communication", communication, 'reference_doctype') == 'Beratung':
                communication_belongs_to_beratung = frappe.db.get_value("Communication", communication, 'reference_name')
            else:
                com = frappe.get_doc("Communication", communication)
                for tl in com.timeline_links:
                    if tl.link_doctype == 'Beratung':
                        communication_belongs_to_beratung = tl.link_name
            
            if communication_belongs_to_beratung:
                beratung = communication_belongs_to_beratung
                # check for -zip and delete if neccessary
                no_zip = True
                if ".zip" in file_record.file_url:
                    no_zip = False
                    frappe.get_doc("Beratung", beratung).add_comment('Comment', 'Der Anhang {0} musste aus sicherheitstechnischen Gründen entfernt werden.'.format(file_record.file_name))
                    file_record.delete()
                
                if no_zip:
                    # copy file and link to beratung
                    from copy import deepcopy
                    new_file = deepcopy(file_record)
                    new_file.name = None
                    new_file.content = None
                    new_file.attached_to_doctype = 'Beratung'
                    new_file.attached_to_name = beratung
                    new_file.insert(ignore_permissions=True)
    elif file_record.attached_to_doctype == 'Beratung':
        if file_record.folder == "Home/Attachments":
            # siehe auch sync_attachments_and_beratungs_table
            vorhanden = frappe.db.sql("""SELECT COUNT(`name`) AS `qty` FROM `tabBeratungsdateien` WHERE `file` = '{fileurl}' AND `parent` = '{beratung}'""".format(\
                fileurl=file_record.file_url.replace("'", "''"), \
                beratung=file_record.attached_to_name), as_dict=True)[0].qty
            if vorhanden < 1:
                b = frappe.get_doc("Beratung", file_record.attached_to_name)
                row = b.append('dokumente', {})
                row.file = file_record.file_url
                row.filename = file_record.file_name
                row.document_date = file_record.beratung_datei_datum or None
                if file_record.beratung_datei_typ in ['Mietvertrag', 'Mietzinserhöhung', 'Mietzinsherabsetzung', 'Vergleich/Urteil', 'Vereinbarung', 'sonstige Vertragsänderung', 'Sonstiges']:
                    row.document_type = file_record.beratung_datei_typ
                elif file_record.beratung_datei_typ:
                    row.document_type = 'Sonstiges'
                    row.man_document_type =file_record.beratung_datei_typ
                else:
                    row.document_type = 'Sonstiges'
                b.save(ignore_permissions=True)

def sync_attachments_and_beratungs_table(doc, event):
    if doc.doctype == "Beratung":
        old_doc = doc._doc_before_save or False
        if old_doc:
            try:
                if old_doc.dokumente and doc.dokumente:
                    if len(old_doc.dokumente) < len(doc.dokumente):
                        # es wurde ein File zur Dokumenten Table hinzugefügt.
                        # hier muss nicht eingegriffen werden, da das File autom. als Attachment gespeichert wird.
                        pass
                    if len(old_doc.dokumente) > len(doc.dokumente):
                        # es wurde ein File aus der Dokumente-Table entfernt, der Filedatensatz muss nun noch gelöscht werden.
                        alte_dok_list = [json.dumps({'file': alt.file, 'name': alt.name}) for alt in old_doc.dokumente]
                        neue_dok_list = [json.dumps({'file': neu.file, 'name': neu.name}) for neu in doc.dokumente]
                        diff = list(set(alte_dok_list).difference(set(neue_dok_list)))
                        for entry_to_delete in diff:
                            file_to_delete = json.loads(entry_to_delete)['file']
                            _f = frappe.db.sql("""SELECT `name` FROM `tabFile` WHERE `file_url` = '{file_to_delete}' AND `attached_to_doctype` = 'Beratung' AND `attached_to_name` = '{docname}'""".format(\
                                file_to_delete=file_to_delete, \
                                docname=doc.name), as_dict=True)
                            if len(_f) > 0:
                                f = frappe.get_doc("File", _f[0].name)
                                f.delete()
                elif old_doc.dokumente:
                    for file_to_delete in old_doc.dokumente:
                        _f = frappe.db.sql("""SELECT `name` FROM `tabFile` WHERE `file_url` = '{file_to_delete}' AND `attached_to_doctype` = 'Beratung' AND `attached_to_name` = '{docname}'""".format(\
                            file_to_delete=file_to_delete.file, \
                            docname=doc.name), as_dict=True)
                        if len(_f) > 0:
                            f = frappe.get_doc("File", _f[0].name)
                            f.delete()
                elif doc.dokumente:
                    # es wurde ein File zur Dokumenten Table hinzugefügt.
                    # hier muss nicht eingegriffen werden, da das File autom. als Attachment gespeichert wird.
                    pass
            except Exception as err:
                frappe.log_error("Error:\n{0}\n\nDocument:\n{1}".format(err, str(doc.as_dict())), "sync_attachments_and_beratungs_table")
                pass
        
        # Abgleich anz Files als Attachment und anz. File in Tabelle.
        # Hat es mehr Files als Attachments, so wird das Delta zur Tabelle hinzugefügt.
        file_attachments = frappe.db.sql("""SELECT * FROM `tabFile` WHERE `attached_to_doctype` = 'Beratung' AND `attached_to_name` = '{docname}'""".format(\
                            docname=doc.name), as_dict=True)
        if len(file_attachments) > 0:
            start_sync = False
            if not doc.dokumente:
                start_sync = True
            elif len(file_attachments) != len(doc.dokumente):
                start_sync = True
            if start_sync:
                new_row_added = False
                for file_attachment in file_attachments:
                    file_found = False
                    for present_file in doc.dokumente:
                        if present_file.file == file_attachment.file_url:
                            file_found = True
                    if not file_found:
                        row = doc.append('dokumente', {})
                        row.file = file_attachment.file_url
                        row.filename = file_attachment.file_name
                        row.document_date = file_attachment.beratung_datei_datum or None
                        if file_attachment.beratung_datei_typ in ['Mietvertrag', 'Mietzinserhöhung', 'Mietzinsherabsetzung', 'Vergleich/Urteil', 'Vereinbarung', 'sonstige Vertragsänderung', 'Sonstiges']:
                            row.document_type = file_attachment.beratung_datei_typ
                        elif file_attachment.beratung_datei_typ:
                            row.document_type = 'Sonstiges'
                            row.man_document_type =file_attachment.beratung_datei_typ
                        else:
                            row.document_type = 'Sonstiges'
                        new_row_added = True
                if new_row_added:
                    doc.save()
    
    if doc.doctype == 'File':
        # Diese Funktion synchronisiert nur das entfernen, für die Anlage siehe sync_mail_attachements
        if doc.attached_to_doctype == 'Beratung':
            vorhanden = frappe.db.sql("""SELECT `name` FROM `tabBeratungsdateien` WHERE `file` = '{fileurl}' AND `parent` = '{beratung}'""".format(fileurl=doc.file_url, \
                beratung=doc.attached_to_name), as_dict=True)
            if len(vorhanden) > 0:
                files_to_delete = [v.name for v in vorhanden]
                b = frappe.get_doc("Beratung", doc.attached_to_name)
                for row in b.dokumente:
                    if row.name in files_to_delete:
                        b.remove(row)
                b.save()

@frappe.whitelist()
def erstelle_todo(owner, beratung, description=False, datum=False, notify=0, mitgliedschaft=None):
    description_string = description or ''
    if mitgliedschaft:
        description_string += '<br><br><a href="/desk#Form/Mitgliedschaft/{0}">Link zur Mitgliedschaft</a>'.format(mitgliedschaft)
    todo = frappe.get_doc({
        "doctype":"ToDo",
        "owner": owner,
        "reference_type": "Beratung",
        "reference_name": beratung,
        "description": description_string,
        "priority": "Medium",
        "status": "Open",
        "date": datum or '',
        "assigned_by": frappe.session.user
    }).insert(ignore_permissions=True)
    
    # notify
    if cint(notify) == 1:
        from frappe.desk.form.assign_to import notify_assignment
        notify_assignment(todo.assigned_by, todo.owner, todo.reference_type, todo.reference_name, action='ASSIGN',\
                 description=todo.description, notify=notify)
    return

@frappe.whitelist()
def get_termin_mail_txt(von, bis, art, ort, telefonnummer, mitgliedschaft=None, berater_in=None, faktura_kunde=None):
    berater_in_name = frappe.get_doc("Termin Kontaktperson", berater_in).kontakt if berater_in else ''
    index = 0
    von = json.loads(von)
    bis = json.loads(bis)
    anrede = ''
    sektion = ''
    if mitgliedschaft:
        anrede = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, "briefanrede")
        sektion = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, "sektion_id")
        sprache = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, "language")
    else:
        if faktura_kunde:
            anrede = get_anredekonvention_kunde(kunde=faktura_kunde)
            sektion = frappe.db.get_value("Kunden", faktura_kunde, "sektion_id")
            sprache = frappe.db.get_value("Kunden", faktura_kunde, "language")
    default_terminbest_hinweis_de = frappe.db.get_value("Sektion", sektion, "default_terminbest_hinweis_de") or ''
    default_terminbest_hinweis_fr = frappe.db.get_value("Sektion", sektion, "default_terminbest_hinweis_fr") or ''
    #mail_txt = ''
    mail_txt = '<div>{0}<br><br></div>'.format(anrede)
    subject = ''
    
    for entry in von:
        # Berechne die Dauer des Beratungstermins
        von_datetime = datetime.strptime(von[index], "%Y-%m-%d %H:%M:%S")
        bis_datetime = datetime.strptime(bis[index], "%Y-%m-%d %H:%M:%S")
        dauer_termin = str(int((bis_datetime - von_datetime).total_seconds() / 60))

        von_datum = getdate(entry)
        ort_info = frappe.db.get_value("Beratungsort", ort, "infofeld") or ''
        if sprache == 'fr':
            subject += "Rendez-vous ASLOCA: {wochentag}, {datum} à {von}".format(wochentag=_(von_datum.strftime('%A'), sprache), \
                                                                        datum=von_datum.strftime('%d.%m.%y'), \
                                                                        von=":".join(von[index].split(" ")[1].split(":")[:2]))
            # mail_txt += '<p>Bonjour,</p>'
            if art == 'telefonisch':
                mail_txt += """
                    <div>Nous avons réservé pour vous le rendez-vous téléphonique suivant:
                        <br><b>{wochentag}, {datum} de {von} à {bis} heures (durée: {dauer_termin} min)</b>
                        <br>Notre consultant* {berater_in} vous appellera au numéro suivant:
                        <br><b>{telefonnummer}</b>
                        <br><br>{default_terminbest_hinweis}
                    </div>
                """.format(wochentag=_(von_datum.strftime('%A'), sprache), datum=von_datum.strftime('%d.%m.%y'), \
                        von=":".join(von[index].split(" ")[1].split(":")[:2]), \
                        bis=":".join(bis[index].split(" ")[1].split(":")[:2]), \
                        dauer_termin=dauer_termin, \
                        telefonnummer=telefonnummer, berater_in=berater_in_name, \
                        default_terminbest_hinweis = default_terminbest_hinweis_fr.replace('\r','<br>').replace('\n','<br>'))
            else:
                mail_txt += """
                    <div>Nous avons réservé pour vous le rendez-vous suivant:
                        <br><b>{wochentag}, {datum} de {von} à {bis} heures (durée: {dauer_termin} min)</b>
                        <br>Notre consultant* {berater_in} vous attend à <b>{ort}</b> :
                        <br>{ort_info}
                        <br><br>{default_terminbest_hinweis}
                    </div>
                """.format(wochentag=_(von_datum.strftime('%A'), sprache), datum=von_datum.strftime('%d.%m.%y'), \
                        von=":".join(von[index].split(" ")[1].split(":")[:2]), \
                        bis=":".join(bis[index].split(" ")[1].split(":")[:2]), \
                        dauer_termin=dauer_termin, \
                        ort_info="{0}".format(ort_info) if ort_info else '', \
                        ort=ort.replace("({0})".format(sektion), "").strip(), \
                        berater_in=berater_in_name, \
                        default_terminbest_hinweis = default_terminbest_hinweis_fr.replace('\r','<br>').replace('\n','<br>'))
        else:
            subject += "Ihr Beratungstermin MV: {wochentag}., {datum} um {von}".format(wochentag=_(von_datum.strftime('%A'))[:2], \
                                                                            datum=von_datum.strftime('%d.%m.%y'), \
                                                                            von=":".join(von[index].split(" ")[1].split(":")[:2]))
            # mail_txt += '<p>Guten Tag</p>'
            if art == 'telefonisch':
                mail_txt += """
                    <div>Wir haben für Sie folgenden <b>Termin für eine telefonische Beratung</b> reserviert:
                        <br><b>{wochentag}, {datum} von {von} bis {bis} Uhr (Dauer: {dauer_termin} Min)</b>
                        <br>Unser*e Berater*in {berater_in} wird Sie unter dieser Nummer anrufen:
                        <br><b>{telefonnummer}</b>
                        <br><br>{default_terminbest_hinweis}
                    </div>
                """.format(wochentag=_(von_datum.strftime('%A'), sprache), datum=von_datum.strftime('%d.%m.%y'), \
                        von=":".join(von[index].split(" ")[1].split(":")[:2]), \
                        bis=":".join(bis[index].split(" ")[1].split(":")[:2]), \
                        dauer_termin=dauer_termin, \
                        telefonnummer=telefonnummer, berater_in=berater_in_name, \
                        default_terminbest_hinweis = default_terminbest_hinweis_de.replace('\r','<br>').replace('\n','<br>') if default_terminbest_hinweis_de else '')
            else:
                mail_txt += """
                    <div>Wir haben für Sie folgenden <b>Termin für eine persönliche Beratung</b> reserviert:
                        <br><b>{wochentag}, {datum} von {von} bis {bis} Uhr (Dauer: {dauer_termin} Min)</b>
                        <br>Unser*e Berater*in {berater_in} erwartet Sie in <b>{ort}</b>:
                        <br>{ort_info}
                        <br><br>{default_terminbest_hinweis}
                    </div>
                """.format(wochentag=_(von_datum.strftime('%A'), sprache), datum=von_datum.strftime('%d.%m.%y'), \
                        von=":".join(von[index].split(" ")[1].split(":")[:2]), \
                        bis=":".join(bis[index].split(" ")[1].split(":")[:2]), \
                        dauer_termin=dauer_termin, \
                        ort_info="{0}".format(ort_info).replace(', ','<br>') if ort_info else '', \
                        ort=ort.replace("({0})".format(sektion), "").strip(), \
                        berater_in=berater_in_name, \
                        default_terminbest_hinweis = default_terminbest_hinweis_de.replace('\r','<br>').replace('\n','<br>'))
        index += 1

    return {
        'mail_txt': mail_txt,
        'subject': subject
    }

@frappe.whitelist()
def get_termin_block_data(abp_zuweisungen):
    if not isinstance(abp_zuweisungen, str) or not abp_zuweisungen:
        frappe.throw("Bitte wählen Sie mindestens einen Termin aus.")
    if abp_zuweisungen.startswith("-"):
        abp_zuweisungen = abp_zuweisungen.replace("-", "", 1)
    return_data = []
    for abp_zuweisung in abp_zuweisungen.split("-"):
        if not abp_zuweisung:
            frappe.throw("Die Terminauswahl enthält eine ungültige Slot-Referenz. Bitte wählen Sie die Termine erneut aus.")
        if check_doppelbuchung(abp_zuweisung) > 0:
            frappe.throw("Der gewählte Termin wurde in der Zwischenzeit leider bereits gebucht.")

        slot = frappe.db.get_value("APB Zuweisung", abp_zuweisung, ['from_time', 'to_time', 'date', 'beratungstyp', 'beratungsperson'], as_dict=True)
        if not slot:
            frappe.throw("Ein gewählter Termin existiert nicht mehr. Bitte wählen Sie die Termine erneut aus.")
        return_data.append({
            'referenz': abp_zuweisung,
            'von': slot.from_time,
            'bis': slot.to_time,
            'date': slot.date,
            'beratungstyp': slot.beratungstyp,
            'beratungsperson': slot.beratungsperson
        })
    # Prüft Existenz, Berater*in und Ort für alle gewählten Slots.
    get_berater_in_und_orte_aus_slots(return_data)
    return return_data

def get_berater_in_und_orte_aus_slots(termin_block_data, sperren=False):
    if not isinstance(termin_block_data, list) or not termin_block_data:
        frappe.throw("Bitte wählen Sie mindestens einen Termin aus.")
    referenzen = []
    for termin in termin_block_data:
        if not isinstance(termin, dict) or not isinstance(termin.get('referenz'), str) or not termin['referenz']:
            frappe.throw("Die Terminauswahl enthält eine ungültige Slot-Referenz. Bitte wählen Sie die Termine erneut aus.")
        referenzen.append(termin['referenz'])
    if len(set(referenzen)) != len(referenzen):
        frappe.throw("Ein Termin wurde mehrfach ausgewählt. Bitte wählen Sie die Termine erneut aus.")

    slots = {}
    if sperren:
        # Gleiche Reihenfolge bei Mehrfachauswahl, die Sperren gelten bis zum Request-Commit!
        for referenz in sorted(referenzen):
            slot = frappe.db.sql("""
                SELECT `beratungsperson`, `art_ort`
                FROM `tabAPB Zuweisung`
                WHERE `name` = %s FOR UPDATE
            """, (referenz,), as_dict=True)
            if not slot:
                frappe.throw("Ein gewählter Termin existiert nicht mehr. Bitte wählen Sie die Termine erneut aus.")
            slots[referenz] = slot[0]
        
        belegt = frappe.db.sql("""
            SELECT `name` FROM `tabBeratung Termin`
            WHERE `abp_referenz` IN ({0})
            LIMIT 1 FOR UPDATE
        """.format(', '.join(['%s'] * len(referenzen))), tuple(sorted(referenzen)))
        if belegt:
            frappe.throw("Der gewählte Termin wurde in der Zwischenzeit leider bereits gebucht.")

    berater_in = None
    orte = {}
    for referenz in referenzen:
        slot = slots[referenz] if sperren else frappe.db.get_value(
            "APB Zuweisung", referenz, ['beratungsperson', 'art_ort'], as_dict=True)
        if not slot:
            frappe.throw("Ein gewählter Termin existiert nicht mehr. Bitte wählen Sie die Termine erneut aus.")
        if not slot.beratungsperson or not slot.art_ort:
            frappe.throw("Bei einem gewählten Termin fehlt die Berater*in oder der Ort. Bitte korrigieren Sie den Arbeitsplan.")
        if berater_in and berater_in != slot.beratungsperson:
            frappe.throw("Die gewählten Termine gehören zu unterschiedlichen Berater*innen ({0} / {1}). Bitte nur Termine einer Person wählen.".format(berater_in, slot.beratungsperson))
        berater_in = slot.beratungsperson
        orte[referenz] = slot.art_ort
    return berater_in, orte

def check_doppelbuchung(abp_zuweisung):
    return frappe.db.sql("""
        SELECT COUNT(`name`) AS `qty`
        FROM `tabBeratung Termin`
        WHERE `abp_referenz` = %s
    """, (abp_zuweisung,), as_dict=True)[0].qty

@frappe.whitelist()
def get_tel_for_termin(mitgliedschaft=None, faktura_kunde=None):
    if not mitgliedschaft and not faktura_kunde:
        return ''
    
    if mitgliedschaft:
        tel = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, 'tel_m_1')
        if tel:
            return tel
        tel = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, 'tel_p_1')
        if tel:
            return tel
        tel = frappe.db.get_value("Mitgliedschaft", mitgliedschaft, 'tel_g_1')
        if tel:
            return tel
    
    if faktura_kunde:
        tel = frappe.db.get_value("Kunden", faktura_kunde, 'tel_m')
        if tel:
            return tel
        tel = frappe.db.get_value("Kunden", faktura_kunde, 'tel_p')
        if tel:
            return tel
        tel = frappe.db.get_value("Kunden", faktura_kunde, 'tel_g')
        if tel:
            return tel
    
    return ''

'''
    ------------------------------------------------
    #2029: Pre-One-MVZH (Wird NACH GO-LIFE ENTFERNT)
    ------------------------------------------------
'''
def send_to_sp():
    '''
    Diese Mthode sendet alle entsprechend markierten Beratungen an die SP.
    Achtung: Da die Beratungsanlage vor dem File-Upload stattfindet kann es sein, dass teilweise die Dokumente nicht mitgesendet werden!
    '''
    from mvd.mvd.v2.api import create_beratungs_log
    from mvd.mvd.service_plattform.api import send_beratung
    from mvd.mvd.doctype.mitgliedschaft.utils import prepare_mvm_for_sp
    from frappe.utils.data import get_datetime_str
    from mvd.mvd.utils.daily_jobs import set_trigger_sp_api

    if cint(frappe.db.get_single_value('Service Plattform API', 'pre_one_aktivierung')) == 1:
        set_trigger_sp_api_triggered = set_trigger_sp_api()

        if not int(frappe.db.get_single_value('Service Plattform API', 'send_beratung_to_sp_unterbrechen')) == 1:
            try:
                beratungen = frappe.db.sql("""SELECT `name` FROM `tabBeratung` WHERE `trigger_api` = 1""", as_dict=True)
                for ber in beratungen:
                    beratung = frappe.get_doc("Beratung", ber.name)
                    if beratung.sektion_id == 'MVZH':
                        mitgliedschaft = frappe.get_doc("Mitgliedschaft", beratung.mv_mitgliedschaft)
                        prepared_mvm = prepare_mvm_for_sp(mitgliedschaft)
                        dokumente = []
                        files = frappe.db.sql("""SELECT `name`, `file_name` FROM `tabFile` WHERE `attached_to_name` = '{0}'""".format(beratung.name), as_dict=True)
                        for dok in files:
                            dok_data = {
                                "beratungDokumentId": dok.name,
                                "name": dok.file_name,
                                "datum": get_datetime_str(beratung.start_date).replace(" ", "T"),
                                "typ": str(dok.file_name.split(".")[len(dok.file_name.split(".")) - 1])
                            }
                            dokumente.append(dok_data)
                            
                        json_to_send = {
                            "beratungId": beratung.name,
                            "mitglied": prepared_mvm,
                            "datumEingang": get_datetime_str(beratung.start_date).replace(" ", "T"),
                            "beratungskategorie": 'Mietzinserhöhung' if beratung.beratungskategorie == '202 - Mietzinserhöhung' else 'Mietzinssenkung' if beratung.beratungskategorie == '203 - Mietzinssenkung' else 'Allgemeine Anfrage',
                            "telefonPrivatMobil": beratung.telefon_privat_mobil,
                            "email": beratung.raised_by,
                            "anderesMietobjekt": beratung.anderes_mietobjekt,
                            "frage": beratung.frage,
                            "datumBeginnFrist": get_datetime_str(beratung.datum_mietzinsanzeige).replace(" ", "T") if beratung.datum_mietzinsanzeige else get_datetime_str(beratung.start_date).replace(" ", "T"),
                            "dokumente": dokumente
                        }
                        
                        create_beratungs_log(error=0, info=1, beratung=beratung.name, method='send_to_sp', title='Beratung an SP gesendet', json="{0}".format(str(json_to_send)))
                        send_beratung(json_to_send, beratung.name)
                    
                    # remove mark for SP API
                    frappe.db.set_value("Beratung", beratung.name, 'trigger_api', 0, update_modified=False)
            except Exception as err:
                # allgemeiner Fehler
                create_beratungs_log(error=1, info=0, beratung=None, method='send_to_sp', title='Exception', json="{0}".format(str(err)))
