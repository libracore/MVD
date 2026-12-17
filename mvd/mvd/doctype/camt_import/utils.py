# -*- coding: utf-8 -*-
# Copyright (c) 2022-2026, libracore AG and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from bs4 import BeautifulSoup
import six
import random
import time
from frappe.utils.data import add_days, today, getdate
from mvd.mvd.doctype.camt_import.helpers import *
from frappe.utils import cint, flt
from mvd.mvd.doctype.camt_import.reset_protokoll import mit_protokoll, merke_vorzustand
from mvd.mvd.doctype.camt_import.einlese_cache import einlese_cache, leere_einlese_cache
from mvd.mvd.doctype.camt_import.fortschritt import melden as melde_fortschritt

QRR_SINVS = {}

def preload_qrr_sinvs():
    QRR_SINVS.clear()
    sinvs = frappe.db.sql("""SELECT
                                `name` AS `sinv`,
                                `customer`,
                                `mv_mitgliedschaft`,
                                `mv_kunde`,
                                `outstanding_amount`,
                                `sektion_id` AS `sektion`,
                                `company`,
                                `rechnungs_bankkonto`,
                                REPLACE(`esr_reference`, ' ', '') AS `esr_reference`
                            FROM `tabSales Invoice`
                            WHERE `docstatus` = 1
                            AND `outstanding_amount` > 0""", as_dict=True)
    for sinv in sinvs:
        QRR_SINVS[sinv.esr_reference] = sinv

def create_unpaid_sinv(fak, betrag, camt_import=None, commit=True, bankkonto_abweichung_erlaubt=False):
    """
    Diese Funktion wandelt durch den Zahlungsdatensatz gefundene Fakultative Rechnungen in Sales Invoices um
    """
    fak_doc = frappe.get_doc("Fakultative Rechnung", fak)
    if fak_doc.status == 'Unpaid':
        abweichung = get_matching_abweichung(fak_doc, camt_import)
        if abweichung and (not bankkonto_abweichung_erlaubt or any(
                row['feld'] != 'Bankkonto' for row in abweichung['matching_abweichungen'])):
            return abweichung
        
        merke_vorzustand('Fakultative Rechnung', fak_doc.name, ['status', 'bezahlt_via', 'modified', 'modified_by'])
        # umwandlung Fakultative Rechnung in Sales Invoice
        mitgliedschaft = frappe.get_doc("Mitgliedschaft", fak_doc.mv_mitgliedschaft)
        sektion = frappe.get_doc("Sektion", mitgliedschaft.sektion_id)
        company = frappe.get_doc("Company", sektion.company)

        if camt_import is not None and sektion.company != camt_import.company:
            return get_matching_abweichung({
                'doctype': 'Fakultative Rechnung',
                'name': fak_doc.name,
                'company': sektion.company,
                'sektion_id': fak_doc.sektion_id,
                'rechnungs_bankkonto': fak_doc.get('rechnungs_bankkonto')
            }, camt_import)
        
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
        
        if fak_doc.typ == 'HV':
            betrag = sektion.betrag_hv
            item = [{"item_code": sektion.hv_artikel, "qty": 1, "rate": fak_doc.betrag}]
        else:
            spenden_artikel_details = frappe.get_doc("Item", sektion.spenden_artikel)
            item = [{
                "item_code": sektion.spenden_artikel,
                "qty": 1, "rate": betrag,
                "conversion_factor": 1,
                "description": spenden_artikel_details.description,
                "uom": spenden_artikel_details.stock_uom,
                "income_account": spenden_artikel_details.item_defaults[0].income_account,
                "cost_center": spenden_artikel_details.item_defaults[0].selling_cost_center
            }]
        sinv = frappe.get_doc({
            "doctype": "Sales Invoice",
            "ist_mitgliedschaftsrechnung": 0,
            "ist_hv_rechnung": 1 if fak_doc.typ == 'HV' else 0,
            "ist_spenden_rechnung": 0 if fak_doc.typ == 'HV' else 1,
            "mv_mitgliedschaft": fak_doc.mv_mitgliedschaft,
            "company": sektion.company,
            "rechnungs_bankkonto": get_matching_bankkonto(fak_doc) if camt_import is not None else fak_doc.get("rechnungs_bankkonto"),
            "cost_center": company.cost_center,
            "customer": customer,
            "customer_address": address,
            "contact_person": contact,
            'mitgliedschafts_jahr': fak_doc.bezugsjahr if fak_doc.bezugsjahr and fak_doc.bezugsjahr > 0 else int(getdate(today()).strftime("%Y")),
            'due_date': add_days(today(), 30),
            'debit_to': company.default_receivable_account,
            'sektions_code': str(sektion.sektion_id) or '00',
            'sektion_id': fak_doc.sektion_id,
            "items": item,
            "inkl_hv": 0,
            "esr_reference": fak_doc.qrr_referenz
        })
        sinv.insert(ignore_permissions=True)
        
        # submit workaround weil submit ignore_permissions=True nicht kennt
        sinv.docstatus = 1
        sinv.save(ignore_permissions=True)
        
        fak_doc.status = 'Paid'
        fak_doc.bezahlt_via = sinv.name
        fak_doc.save(ignore_permissions=True)

        if commit:
            frappe.db.commit()
        
        return {
                'sinv': sinv.name,
                'customer': sinv.customer,
                'mv_mitgliedschaft': sinv.mv_mitgliedschaft,
                'mv_kunde': sinv.mv_kunde,
                'outstanding_amount': sinv.outstanding_amount,
                'sektion': sinv.sektion_id,
                'company': sinv.company,
                'rechnungs_bankkonto': sinv.get('rechnungs_bankkonto')
            }
    else:
        # Fakultative Rechnung wurde bereits beglichen -> erzeuge ungebuchte, aber zugewiesene Zahlung
        return False

@mit_protokoll
def zahlungen_einlesen(camt_file, camt_import, nachladen=False):
    with einlese_cache(camt_import):
        return _zahlungen_einlesen(camt_file, camt_import, nachladen=nachladen)

def _zahlungen_einlesen(camt_file, camt_import, nachladen=False):
    """
    Diese Funktion list das CAMT-File aus und erzeugt für alle darin enthaltenen Eingangszahlungen einen Payment Entry
    """
    camt_import = frappe.get_doc("CAMT Import", camt_import)
    pruefe_camt_iban(camt_file, camt_import)
    account = camt_import.account
    sektion = camt_import.sektion_id
    company = camt_import.company
    
    commit_counter = 1
    
    transaction_entries = camt_file.find_all('ntry')
    total = sum(1 for transaction in camt_file.find_all('txdtls') if transaction.find('cdtdbtind') and transaction.find('cdtdbtind').get_text() == 'CRDT')
    done = 0
    schritt = 'Nachladen' if nachladen else 'Einlesen'
    melde_fortschritt(camt_import.name, schritt, done, total)
    
    # Set/Reset CAMT Base Data
    frappe.db.set_value('CAMT Import', camt_import.name, 'camt_file_datum', frappe.utils.get_datetime(camt_file.document.bktocstmrdbtcdtntfctn.grphdr.credttm.get_text().split("T")[0]).strftime('%Y-%m-%d'))
    frappe.db.set_value('CAMT Import', camt_import.name, 'camt_taxen', 0)
    frappe.db.set_value('CAMT Import', camt_import.name, 'camt_amount', 0)

    for entry in transaction_entries:
        entry_soup = BeautifulSoup(six.text_type(entry), 'lxml')
        date = entry_soup.bookgdt.dt.get_text().split("+")[0]
        transactions = entry_soup.find_all('txdtls')
        # fetch entry amount as fallback
        entry_amount = float(entry_soup.amt.get_text())
        entry_currency = entry_soup.amt['ccy']
        for transaction in transactions:
            transaction_soup = BeautifulSoup(six.text_type(transaction), 'lxml')
            ist_gutschrift = bool(transaction_soup.find('cdtdbtind') and transaction_soup.find('cdtdbtind').get_text() == 'CRDT')
            try:
                unique_reference = transaction_soup.refs.acctsvcrref.get_text()
                amount = float(transaction_soup.amt.get_text())
                try:
                    camt_amount = float(frappe.db.get_value('CAMT Import', camt_import.name, 'camt_amount')) + amount
                    frappe.db.set_value('CAMT Import', camt_import.name, 'camt_amount', camt_amount)
                except:
                    pass
                currency = transaction_soup.amt['ccy']
                try:
                    camt_taxes = float(frappe.db.get_value('CAMT Import', camt_import.name, 'camt_taxen')) + float(transaction_soup.chrgs.ttlchrgsandtaxamt.get_text())
                    frappe.db.set_value('CAMT Import', camt_import.name, 'camt_taxen', camt_taxes)
                except:
                    pass
                try:
                    party_soup = BeautifulSoup(six.text_type(transaction_soup.dbtr), 'lxml')
                    customer_name = party_soup.nm.get_text()
                    try:
                        street = party_soup.strtnm.get_text()
                        try:
                            street_number = party_soup.bldgnb.get_text()
                            address_line = "{0} {1}".format(street, street_number)
                        except:
                            address_line = street
                    except:
                        address_line = ""
                    try:
                        plz = party_soup.pstcd.get_text()
                    except:
                        plz = ""
                    try:
                        town = party_soup.twnnm.get_text()
                    except:
                        town = ""
                    try:
                        country = party_soup.ctry.get_text()
                    except:
                        party_iban = ""
                    customer_address = "{0}, {1}, {2}".format(address_line, plz, town)
                    try:
                        customer_iban = "{0}".format(transaction_soup.dbtracct.id.iban.get_text())
                    except:
                        customer_iban = ""
                except:
                    # CRDT: use RltdPties:Dbtr
                    #party_soup = BeautifulSoup(str(transaction_soup.txdtls.rltdpties.dbtr)) 
                    try:
                        customer_iban = transaction_soup.dbtracct.id.iban.get_text()
                    except Exception as e:
                        customer_iban = ""
                        # key related parties not found / no customer info
                        customer_name = "Postschalter"
                        customer_address = ""
                try:
                    charges = float(transaction_soup.chrgs.ttlchrgsandtaxamt.get_text())
                except:
                    charges = 0.0
                # paid or received: (DBIT: paid, CRDT: received)
                credit_debit = transaction_soup.cdtdbtind.get_text()
                try:
                    # try to find ESR reference
                    transaction_reference = transaction_soup.rmtinf.strd.cdtrrefinf.ref.get_text()
                except:
                    try:
                        # try to find a user-defined reference (e.g. SINV.)
                        transaction_reference = transaction_soup.rmtinf.ustrd.get_text()
                    except:
                        try:
                            # try to find an end-to-end ID
                            transaction_reference = transaction_soup.refs.endtoendid.get_text()
                        except:
                            transaction_reference = unique_reference
                if credit_debit == "CRDT":
                    # erfasse ausgelesene Zahlung in CAMT-Import
                    if not nachladen:
                        erfasse_ausgelesene_zahlungen(transaction_reference, unique_reference, date, amount, camt_import.name)
                    
                    # erfasse Payment Entry
                    erstelle_zahlung(date=date, to_account=account, received_amount=amount, 
                        transaction_id=unique_reference, remarks="QRR: {0}, {1}, {2}, IBAN: {3}".format(
                        transaction_reference, customer_name, customer_address, customer_iban), company=company, sektion=sektion, qrr=transaction_reference, camt_import=camt_import.name, nachladen=nachladen)
                    
                    if commit_counter == 100:
                        frappe.db.commit()
                        leere_einlese_cache(camt_import.name)
                        commit_counter = 1
                    else:
                        commit_counter += 1
                    
            except Exception as e:
                # Zahlung konnte nicht ausgelesen werden, entsprechender Errorlog im CAMT-File wird erzeugt
                erfasse_fehlgeschlagenes_auslesen(six.text_type(transaction), e, camt_import.name)
                pass
            finally:
                if ist_gutschrift:
                    done += 1
                    melde_fortschritt(camt_import.name, schritt, done, total)
    
    melde_fortschritt(camt_import.name, schritt, done, total, 'Schliesse Rücksetzprotokoll ab.')
    camt_status_update(camt_import.name, 'Zahlungen eingelesen - verbuche Matches')
    frappe.db.commit()
    return

def _weise_mitgliedschaft_hv_zu(pe, sinv_lookup_data, camt_import, double_payment_control):
    """Einen eindeutigen Restbetrag der offenen Gegenrechnung desselben Jahres zuordnen."""
    rechnung = frappe.db.get_value('Sales Invoice', sinv_lookup_data['sinv'], [
        'name', 'docstatus', 'ist_mitgliedschaftsrechnung', 'ist_hv_rechnung',
        'mv_mitgliedschaft', 'mitgliedschafts_jahr', 'customer', 'company',
        'sektion_id', 'rechnungs_bankkonto', 'currency', 'debit_to'
    ], as_dict=True)
    if (not rechnung or rechnung.docstatus != 1 or not rechnung.mv_mitgliedschaft
            or not rechnung.mitgliedschafts_jahr
            or bool(rechnung.ist_mitgliedschaftsrechnung) == bool(rechnung.ist_hv_rechnung)):
        return False

    camt = frappe.get_doc('CAMT Import', camt_import)
    restbetrag = flt(pe.received_amount - sinv_lookup_data['outstanding_amount'], 2)
    if (restbetrag <= 0 or flt(pe.paid_amount, 2) != flt(pe.received_amount, 2)
            or rechnung.currency != pe.paid_to_account_currency
            or get_matching_abweichung(rechnung, camt)):
        return False

    # Auch fakultative HV-Rechnungen berücksichtigen, bevor sie in eine SINV umgewandelt werden.
    query = """SELECT name, 'Sales Invoice' AS doctype, outstanding_amount AS betrag,
            customer, company, sektion_id, rechnungs_bankkonto, currency, debit_to
        FROM `tabSales Invoice`
        WHERE docstatus = 1 AND outstanding_amount = %s
        AND mv_mitgliedschaft = %s AND mitgliedschafts_jahr = %s
        AND ist_mitgliedschaftsrechnung = %s AND ist_hv_rechnung = %s
        AND name != %s"""
    values = (restbetrag, rechnung.mv_mitgliedschaft, rechnung.mitgliedschafts_jahr,
        int(bool(rechnung.ist_hv_rechnung)), int(bool(rechnung.ist_mitgliedschaftsrechnung)), rechnung.name)
    if rechnung.ist_mitgliedschaftsrechnung:
        query += """ UNION ALL
            SELECT name, 'Fakultative Rechnung' AS doctype, betrag,
                NULL AS customer, company, sektion_id, rechnungs_bankkonto,
                NULL AS currency, NULL AS debit_to
            FROM `tabFakultative Rechnung`
            WHERE docstatus = 1 AND status = 'Unpaid' AND typ = 'HV'
            AND betrag = %s AND mv_mitgliedschaft = %s AND bezugsjahr = %s"""
        values += (restbetrag, rechnung.mv_mitgliedschaft, rechnung.mitgliedschafts_jahr)
    kandidaten = frappe.db.sql(query, values, as_dict=True)
    if not kandidaten:
        return False

    # Entwürfe aus früheren Zuordnungsläufen sind im offenen Rechnungsbetrag noch nicht abgezogen.
    namen = [rechnung.name] + [row.name for row in kandidaten if row.doctype == 'Sales Invoice']
    reserviert = dict(frappe.db.sql("""SELECT ref.reference_name, SUM(ref.allocated_amount)
        FROM `tabPayment Entry Reference` ref
        INNER JOIN `tabPayment Entry` pe ON pe.name = ref.parent
        WHERE ref.parenttype = 'Payment Entry' AND ref.reference_doctype = 'Sales Invoice'
        AND pe.docstatus = 0 AND pe.name != %s
        AND ref.reference_name IN ({0})
        GROUP BY ref.reference_name""".format(', '.join(['%s'] * len(namen))), tuple([pe.name] + namen)))
    if flt(reserviert.get(rechnung.name)) > 0:
        return False

    passende = []
    for kandidat in kandidaten:
        if get_matching_abweichung(kandidat, camt):
            continue
        if kandidat.doctype == 'Sales Invoice':
            if (kandidat.customer != rechnung.customer or kandidat.currency != rechnung.currency
                    or kandidat.debit_to != rechnung.debit_to
                    or flt(reserviert.get(kandidat.name)) > 0
                    or flt(double_payment_control.get(kandidat.name)) > 0):
                continue
        passende.append(kandidat)
    if len(passende) != 1:
        return False

    gegenrechnung = passende[0]
    if gegenrechnung.doctype == 'Fakultative Rechnung':
        # Die Umwandlung verwendet den aktuellen Rechnungskunden und die Konten der Mitgliedschaft.
        mitgliedschaft = frappe.get_doc('Mitgliedschaft', rechnung.mv_mitgliedschaft)
        company = frappe.get_cached_doc('Company', rechnung.company)
        if ((mitgliedschaft.rg_kunde or mitgliedschaft.kunde_mitglied) != rechnung.customer
                or mitgliedschaft.sektion_id != rechnung.sektion_id
                or company.default_currency != rechnung.currency
                or company.default_receivable_account != rechnung.debit_to):
            return False
        daten = create_unpaid_sinv(gegenrechnung.name, restbetrag, camt_import=camt, commit=False)
        if not daten or daten.get('matching_abweichungen'):
            return False
        if flt(daten['outstanding_amount'], 2) != restbetrag:
            frappe.throw('Der offene Betrag der erzeugten HV-Rechnung stimmt nicht mit dem Zahlungsrest überein. Bitte prüfen Sie die Zahlung manuell.')
        gegenrechnung_name = daten['sinv']
    else:
        gegenrechnung_name = gegenrechnung.name

    pe.references[-1].allocated_amount = sinv_lookup_data['outstanding_amount']
    row = pe.append('references', {})
    row.reference_doctype = 'Sales Invoice'
    row.reference_name = gegenrechnung_name
    row.allocated_amount = restbetrag
    pe.camt_status = 'Rechnungs Match'
    double_payment_control[rechnung.name] = sinv_lookup_data['outstanding_amount']
    double_payment_control[gegenrechnung_name] = restbetrag
    return True

def weise_rechnung_zu(pe, sinv_lookup_data, camt_import, double_payment_control, ignore_permissions=True):
    received_amount = pe.received_amount
    pe.party = sinv_lookup_data.get('customer')
    pe.mv_mitgliedschaft = sinv_lookup_data.get('mv_mitgliedschaft')
    pe.mv_kunde = sinv_lookup_data.get('mv_kunde')

    row = pe.append('references', {})
    row.reference_doctype = 'Sales Invoice'
    row.reference_name = sinv_lookup_data.get('sinv')

    if sinv_lookup_data.get('sinv') not in double_payment_control:
        double_payment_control[sinv_lookup_data.get('sinv')] = received_amount
        double_payment = False
    else:
        if (double_payment_control[sinv_lookup_data.get('sinv')] + received_amount) <= sinv_lookup_data.get('outstanding_amount'):
            double_payment_control[sinv_lookup_data.get('sinv')] = double_payment_control[sinv_lookup_data.get('sinv')] + received_amount
            double_payment = False
        else:
            double_payment = True

    if (received_amount <= sinv_lookup_data.get('outstanding_amount')) and not double_payment:
        pe.camt_status = 'Rechnungs Match'
        row.allocated_amount = pe.paid_amount
    else:
        # Bevor die Rechnnung als überbezahlt angeschaut wird, wird geprüft ob es ggf. zur Rechnung Mahnungen inkl. Mahngebühren gibt
        offene_mahnung = get_mahnungen(sinv_lookup_data.get('sinv'), sinv_lookup_data.get('mv_mitgliedschaft'), sinv_lookup_data.get('mv_kunde'))
        if offene_mahnung:
            if (received_amount == (sinv_lookup_data.get('outstanding_amount') + offene_mahnung.get("reminder_charge"))):
                # Erstellung, verknüpfung und Begleichung der offenen Mahnungebühr via neue SINV
                if ignore_permissions:
                    mahngebuehr_sinv = create_sinv_from_sinv(sinv_lookup_data.get('sinv'), offene_mahnung.get("reminder_charge"))
                else:
                    mahngebuehr_sinv = create_sinv_from_sinv(sinv_lookup_data.get('sinv'), offene_mahnung.get("reminder_charge"), ignore_permissions=False)
                pe.camt_status = 'Rechnungs Match'
                row.allocated_amount = sinv_lookup_data.get('outstanding_amount')
                sec_row = pe.append('references', {})
                sec_row.reference_doctype = 'Sales Invoice'
                sec_row.reference_name = mahngebuehr_sinv
                sec_row.allocated_amount = offene_mahnung.get("reminder_charge")
            else:
                # Trotz gefundener Mahnung inkl. Mahngebühren überbezahlt
                offene_mahnung = False

        gegenrechnung_zugewiesen = False
        if not offene_mahnung and not double_payment:
            gegenrechnung_zugewiesen = _weise_mitgliedschaft_hv_zu(pe, sinv_lookup_data, camt_import, double_payment_control)

        if not offene_mahnung and not gegenrechnung_zugewiesen:
            if not double_payment:
                pe.camt_status = 'Überbezahlt'
                row.allocated_amount = sinv_lookup_data.get('outstanding_amount')
            else:
                pe.camt_status = 'Überbezahlt'
                bereits_erfasste_zahlungen = double_payment_control[sinv_lookup_data.get('sinv')]
                sinv_outstanding = sinv_lookup_data.get('outstanding_amount')
                diff = sinv_outstanding - bereits_erfasste_zahlungen
                row.allocated_amount = diff if diff > 0 else 0
            camt_ueberzahlung_update(camt_import)

    pe.save(ignore_permissions=ignore_permissions)
    erfasse_rg_match(camt_import)

def get_zahlungen_zum_matchen(camt_import, nur_erster=False):
    query = """
            SELECT pe.name,
            pe.remarks,
            pe.received_amount
            FROM `tabPayment Entry` pe
            LEFT JOIN `tabPayment Entry Reference` ref
                ON ref.parent = pe.name AND ref.parenttype = 'Payment Entry'
            WHERE pe.camt_import = %s
            AND pe.docstatus = 0
            AND ref.parent IS NULL
            AND (`mv_mitgliedschaft` IS NULL OR `mv_mitgliedschaft` = '')
            AND (`mv_kunde` IS NULL OR `mv_kunde` = '')
            """
    if nur_erster:
        query += ' LIMIT 1'
    return frappe.db.sql(query, (camt_import,), as_dict=True)

def zahlungen_matchen(camt_import):
    preload_qrr_sinvs()
    payment_entries = get_zahlungen_zum_matchen(camt_import)
    double_payment_control = {}
    matching_abweichungen = []
    melde_fortschritt(camt_import, 'Matchen', 0, len(payment_entries))

    # Jeder 100er-Block inkl. dem Rücksetzprotokoll ist eine in sich vollständig wiederholbare Transaktion.
    # Bei einem Deadlock-Fehler wird der gesammte 100er-Block komplett zurückgerollt
    # und bis zu 3 mal versucht zu wiederholen, bevor der CAMT-Import als Fehlgeschlagen markiert wird.
    # Siehe auch #2287
    for start in range(0, max(1, len(payment_entries)), 100):
        block = payment_entries[start:start + 100]
        for versuch in range(4):
            kontrollstand = dict(double_payment_control)
            abweichungen = list(matching_abweichungen)
            try:
                referenzen = [pe.remarks.split(", ")[0].replace("QRR: ", "") for pe in block]
                with fak_lookup_cache(camt_import, [ref for ref in referenzen if len(ref) > 26 and ref not in QRR_SINVS]):
                    _zahlungen_matchen_block(camt_import, block, kontrollstand, abweichungen, start, len(payment_entries))
                frappe.db.commit()
            except Exception as err:
                frappe.db.rollback()
                if not _ist_deadlock(err) or versuch == 3:
                    raise
                melde_fortschritt(camt_import, 'Matchen', start, len(payment_entries), 'Datenbanksperre: Wiederhole Zahlungsblock (Versuch {0}/3).'.format(versuch + 1))
                time.sleep(versuch + 1 + random.uniform(0, 0.5))
            else:
                double_payment_control = kontrollstand
                matching_abweichungen = abweichungen
                break

    melde_fortschritt(camt_import, 'Matchen', len(payment_entries), len(payment_entries), 'Schliesse Rücksetzprotokoll ab.')
    return matching_abweichungen

def _ist_deadlock(err):
    return isinstance(err, (frappe.db.InternalError, frappe.db.OperationalError)) and frappe.db.is_deadlocked(err)

@mit_protokoll
def _zahlungen_matchen_block(camt_import, payment_entries, double_payment_control,
        matching_abweichungen, start, total):
    camt_import_doc = frappe.get_doc("CAMT Import", camt_import)
    for index, payment_entry in enumerate(payment_entries):
        transaction_reference = payment_entry.remarks.split(", ")[0].replace("QRR: ", "")
        received_amount = payment_entry.received_amount
        if len(transaction_reference) > 26:
            sinv_lookup_data = sinv_lookup(transaction_reference, received_amount, QRR_SINVS, camt_import=camt_import_doc, commit=False)
            if sinv_lookup_data and sinv_lookup_data.get('matching_abweichungen'):
                eintrag = dict(sinv_lookup_data)
                eintrag['payment_entry'] = payment_entry.name
                matching_abweichungen.append(eintrag)
            elif sinv_lookup_data:
                pe = frappe.get_doc("Payment Entry", payment_entry.name)
                weise_rechnung_zu(pe, sinv_lookup_data, camt_import, double_payment_control)
            else:
                # Könnte Doppelzahlung sein
                mitgliedschaft = suche_mitgliedschaft_aus_pe(payment_entry.name, mitglied_only=True)
                if mitgliedschaft:
                    mitgliedschaft_data = mitgliedschaft_zuweisen(mitgliedschaft=mitgliedschaft)
                    if not mitgliedschaft_data.get("customer"):
                        # Den Standardkunden der Zahlung nicht mit einem leeren Wert überschreiben.
                        matching_abweichungen.append({
                            'payment_entry': payment_entry.name,
                            'reference_doctype': 'Mitgliedschaft',
                            'reference_name': mitgliedschaft_data.get("mitgliedschaft"),
                            'hinweis': 'Der Mitgliedschaft fehlt die Kundenverknüpfung (rg_kunde und kunde_mitglied sind leer). Bitte prüfen Sie die Mitgliedschaft und ordnen Sie die Zahlungen danach erneut zu.'
                        })
                    else:
                        pe = frappe.get_doc("Payment Entry", payment_entry.name)
                        pe.mv_mitgliedschaft= mitgliedschaft_data.get("mitgliedschaft")
                        pe.party = mitgliedschaft_data.get("customer")
                        pe.camt_status = 'Zugewiesen'
                        pe.save(ignore_permissions=True)
                
        melde_fortschritt(camt_import, 'Matchen', start + index + 1, total)
    
    frappe.db.set_value('CAMT Import', camt_import, 'matching_abweichungen', json.dumps(matching_abweichungen, ensure_ascii=False))

def get_rechnungs_matches_zum_verbuchen(camt_import, nur_erster=False):
    """Ungebuchte Rechnungstreffer mit Referenz für Buchungslauf und Button."""
    query = """
        SELECT
            `name`
        FROM `tabPayment Entry`
        WHERE `docstatus` = 0
        AND `camt_import` = %s
        AND `camt_status` = 'Rechnungs Match'
        AND EXISTS (SELECT 1 FROM `tabPayment Entry Reference` ref
            WHERE ref.parent = `tabPayment Entry`.name
            AND ref.parenttype = 'Payment Entry')
    """
    if nur_erster:
        query += ' LIMIT 1'
    return frappe.db.sql(query, (camt_import,), as_dict=True)

def _erfasse_stornierten_beleg(camt_import, pe, err):
    daten = frappe.db.get_value('CAMT Import', camt_import, 'matching_abweichungen')
    abweichungen = json.loads(daten) if daten else []
    abweichungen = [row for row in abweichungen
        if not (row['payment_entry'] == pe.name and row.get('stornierter_beleg'))]
    referenzen = [row for row in pe.references
        if row.reference_doctype and row.reference_name
        and frappe.db.get_value(row.reference_doctype, row.reference_name, 'docstatus') == 2]

    # Auch stornierte Links ausserhalb der Rechnungsreferenzen sichtbar machen
    for row in referenzen or [None]:
        abweichungen.append({
            'payment_entry': pe.name,
            'reference_doctype': row.reference_doctype if row else 'Payment Entry',
            'reference_name': row.reference_name if row else pe.name,
            'stornierter_beleg': True,
            'hinweis': 'Die Zahlung wurde nicht verbucht, weil sie auf einen stornierten Beleg verweist. '
                'Bitte prüfen Sie die Referenzen und ordnen Sie die Zahlung einer gültigen Rechnung zu. '
                'Details: {0}'.format(six.text_type(err))
        })

    frappe.db.set_value('CAMT Import', camt_import, 'matching_abweichungen',
        json.dumps(abweichungen, ensure_ascii=False))

@mit_protokoll
def verbuche_matches(camt_import):
    """
    Diese Funktion verbucht alle Payment Entries mit dem Status 'Rechnungs Match' welche einer Sales Invoice zugeordnet werden konnten
    """
    pes = get_rechnungs_matches_zum_verbuchen(camt_import)
    
    melde_fortschritt(camt_import, 'Verbuchen', 0, len(pes))
    from mvd.mvd.utils.hook_utils import zahlungsbestaetigung_cache

    for start in range(0, len(pes), 100):
        with zahlungsbestaetigung_cache():
            for index, pe in enumerate(pes[start:start + 100], start):
                pe_doc = frappe.get_doc("Payment Entry", pe.name)
                if len(pe_doc.references) > 0:
                    sinv_name = pe_doc.references[0].reference_name
                    sinv_doc = frappe.db.get_value('Sales Invoice', sinv_name, [
                        'ist_mitgliedschaftsrechnung', 'ist_hv_rechnung',
                        'ist_spenden_rechnung', 'ist_sonstige_rechnung'
                    ], as_dict=True)
                    if sinv_doc is None:
                        frappe.throw('Rechnung {0} wurde nicht gefunden.'.format(sinv_name), frappe.DoesNotExistError)
                    pe_doc.camt_status = 'Verbucht'
                    try:
                        pe_doc.save(ignore_permissions=True)
                    except frappe.CancelledLinkError as err:
                        frappe.clear_messages()
                        _erfasse_stornierten_beleg(camt_import, pe_doc, err)
                    else:
                        pe_doc.submit()
                        if sinv_doc.ist_mitgliedschaftsrechnung:
                            camt_mitgliedschaften_update(camt_import)
                        elif sinv_doc.ist_hv_rechnung:
                            camt_hv_update(camt_import)
                        elif sinv_doc.ist_spenden_rechnung:
                            camt_spenden_update(camt_import)
                        elif sinv_doc.ist_sonstige_rechnung:
                            camt_produkte_update(camt_import)
                        camt_gebuchte_zahlung_update(camt_import)
                        frappe.db.commit()
                melde_fortschritt(camt_import, 'Verbuchen', index + 1, len(pes))
    
    melde_fortschritt(camt_import, 'Verbuchen', len(pes), len(pes), 'Schliesse Rücksetzprotokoll ab.')
    camt_status_update(camt_import, 'Verarbeitet')
    frappe.db.commit()
    return

@frappe.whitelist()
def suche_mitgliedschaft_aus_pe(payment_entry, mitglied_only=False):
    data = []
    pe = frappe.get_doc("Payment Entry", payment_entry)
    pe_sektion = pe.sektion_id
    found_mitglied = False # Wird nur im Zusammenhang mit mitglied_only verwendet.
    try:
        # suche alte Zahlungen anhand IBAN
        remarks = pe.remarks_clone.split("IBAN: ")[1]
        if len(remarks) > 0:
            other_pes = frappe.db.sql("""SELECT
                                            `mv_mitgliedschaft` AS `mitgliedschaft`
                                        FROM `tabPayment Entry`
                                        WHERE `remarks_clone` LIKE '%{remarks}%'
                                        AND `name` != '{pe}'
                                        AND `mv_mitgliedschaft` IS NOT NULL""".format(remarks=remarks, pe=pe.name), as_dict=True)
            if len(other_pes) > 0:
                if mitglied_only:
                    found_mitglied = other_pes[0].mitgliedschaft
                
                if not found_mitglied:
                    for entry in other_pes:
                        unabhaengiger_debitor = frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'unabhaengiger_debitor')
                        if pe_sektion == frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id'):
                            if int(unabhaengiger_debitor) == 1:
                                data.append({
                                    'vorname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_vorname') or '',
                                    'nachname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_nachname') or '',
                                    'firma': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_firma') or '',
                                    'sektion': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id') or '',
                                    'status': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'status_c') or '',
                                    'mitgliedschaft': entry.mitgliedschaft,
                                    'quelle': 'IBAN'
                                })
                            else:
                                data.append({
                                    'vorname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'vorname_1') or '',
                                    'nachname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'nachname_1') or '',
                                    'firma': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'firma') or '',
                                    'sektion': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id') or '',
                                    'status': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'status_c') or '',
                                    'mitgliedschaft': entry.mitgliedschaft,
                                    'quelle': 'IBAN'
                                })
    except Exception as err:
        if _ist_deadlock(err):
            raise
        pass
    
    # suche alte Rechnungen anhand QRR-Referenz
    alte_rechnungen = frappe.db.sql("""SELECT
                                        `mv_mitgliedschaft` AS `mitgliedschaft`
                                    FROM `tabSales Invoice`
                                    WHERE REPLACE(`esr_reference`, ' ', '') LIKE '%{qrr}%'
                                    AND `mv_mitgliedschaft` IS NOT NULL""".format(qrr=pe.esr_reference), as_dict=True)
    if len(alte_rechnungen) > 0:
        if mitglied_only:
            found_mitglied = alte_rechnungen[0].mitgliedschaft
        
        if not found_mitglied:
            for entry in alte_rechnungen:
                unabhaengiger_debitor = frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'unabhaengiger_debitor')
                if pe_sektion == frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id'):
                    if int(unabhaengiger_debitor) == 1:
                        data.append({
                            'vorname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_vorname') or '',
                            'nachname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_nachname') or '',
                            'firma': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_firma') or '',
                            'sektion': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id') or '',
                            'status': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'status_c') or '',
                            'mitgliedschaft': entry.mitgliedschaft,
                            'quelle': 'Rechnung'
                        })
                    else:
                        data.append({
                            'vorname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'vorname_1') or '',
                            'nachname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'nachname_1') or '',
                            'firma': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'firma') or '',
                            'sektion': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id') or '',
                            'status': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'status_c') or '',
                            'mitgliedschaft': entry.mitgliedschaft,
                            'quelle': 'Rechnung'
                        })
    
    # suche Fakultative Rechnungen anhand QRR-Referenz
    alte_rechnungen = frappe.db.sql("""SELECT
                                        `mv_mitgliedschaft` AS `mitgliedschaft`
                                    FROM `tabFakultative Rechnung`
                                    WHERE REPLACE(`qrr_referenz`, ' ', '') LIKE '%{qrr}%'
                                    AND `mv_mitgliedschaft` IS NOT NULL""".format(qrr=pe.esr_reference), as_dict=True)
    if len(alte_rechnungen) > 0:
        if mitglied_only:
            found_mitglied = alte_rechnungen[0].mitgliedschaft
        
        if not found_mitglied:
            for entry in alte_rechnungen:
                unabhaengiger_debitor = frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'unabhaengiger_debitor')
                if pe_sektion == frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id'):
                    if int(unabhaengiger_debitor) == 1:
                        data.append({
                            'vorname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_vorname') or '',
                            'nachname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_nachname') or '',
                            'firma': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'rg_firma') or '',
                            'sektion': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id') or '',
                            'status': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'status_c') or '',
                            'mitgliedschaft': entry.mitgliedschaft,
                                'quelle': 'Fakultative Rechnung'
                        })
                    else:
                        data.append({
                            'vorname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'vorname_1') or '',
                            'nachname': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'nachname_1') or '',
                            'firma': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'firma') or '',
                            'sektion': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'sektion_id') or '',
                            'status': frappe.db.get_value('Mitgliedschaft', entry.mitgliedschaft, 'status_c') or '',
                            'mitgliedschaft': entry.mitgliedschaft,
                                'quelle': 'Fakultative Rechnung'
                        })
    if mitglied_only:
        if not found_mitglied:
            return False
        else:
            # Prüfung ob das gefundene Mitglied aktiv ist
            if cint(frappe.db.get_value("Mitgliedschaft", found_mitglied, "aktive_mitgliedschaft")) == 1:
                return found_mitglied
            else:
                # Prüfung anhand mitglied_nr ob es ein aktuelleres Mitglied gibt, da das gefundene inaktiv ist
                mitglied_nr = frappe.db.get_value("Mitgliedschaft", found_mitglied, "mitglied_nr")
                if mitglied_nr and mitglied_nr != 'MV':
                    mitglieder_anhand_mitglied_nr = frappe.db.sql(
                        """
                            SELECT `name`
                            FROM `tabMitgliedschaft`
                            WHERE `mitglied_nr` = '{0}'
                            ORDER BY `creation` DESC;
                        """.format(mitglied_nr),
                        as_dict=True
                    )
                    if len(mitglieder_anhand_mitglied_nr) > 0:
                        return mitglieder_anhand_mitglied_nr[0].name
                    else:
                        return found_mitglied
    
    return data

@frappe.whitelist()
def mitgliedschaft_zuweisen(mitgliedschaft, faktura=False, pe_sektion=None):
    if not faktura:
        mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)
        if pe_sektion and pe_sektion != mitgliedschaft.sektion_id:
            frappe.throw("Die Sektion der Mitgliedschaft stimmt nicht mit der Sektion der Zahlung überein!")
        if mitgliedschaft.rg_kunde:
            return {
                'mitgliedschaft': mitgliedschaft.name,
                'customer': mitgliedschaft.rg_kunde
            }
        else:
            return {
                'mitgliedschaft': mitgliedschaft.name,
                'customer': mitgliedschaft.kunde_mitglied
            }
    else:
        faktura = frappe.get_doc("Kunden", mitgliedschaft)
        if pe_sektion and pe_sektion != faktura.sektion_id:
            frappe.throw("Die Sektion des Faktura-Kunden stimmt nicht mit der Sektion der Zahlung überein!")
        if faktura.mv_mitgliedschaft:
            mitgliedschaft = frappe.get_doc("Mitgliedschaft", faktura.mv_mitgliedschaft)
            if mitgliedschaft.rg_kunde:
                return {
                    'mitgliedschaft': mitgliedschaft.name,
                    'customer': mitgliedschaft.rg_kunde,
                    'faktura': faktura.name
                }
            else:
                return {
                    'mitgliedschaft': mitgliedschaft.name,
                    'customer': mitgliedschaft.kunde_mitglied,
                    'faktura': faktura.name
                }
        else:
            if faktura.rg_kunde:
                return {
                    'mitgliedschaft': '',
                    'customer': faktura.rg_kunde,
                    'faktura': faktura.name
                }
            else:
                return {
                    'mitgliedschaft': '',
                    'customer': faktura.kunde_kunde,
                    'faktura': faktura.name
                }

@frappe.whitelist()
@mit_protokoll
def mit_spende_ausgleichen(pe, spendenlauf_referenz=None):
    payment_entry = frappe.get_doc("Payment Entry", pe)
    mitgliedschaft = payment_entry.mv_mitgliedschaft
    
    # erstelle fr
    from mvd.mvd.doctype.fakultative_rechnung.fakultative_rechnung import create_hv_fr
    fr = create_hv_fr(mitgliedschaft, betrag_spende=payment_entry.unallocated_amount, spendenlauf_referenz=spendenlauf_referenz)
    
    # erstelle sinv aus fr
    sinv = create_unpaid_sinv(fr, betrag=payment_entry.unallocated_amount)['sinv']
    
    # match sinv mit pe
    row = payment_entry.append('references', {})
    row.reference_doctype = "Sales Invoice"
    row.reference_name = sinv
    row.due_date = add_days(today(), 30)
    row.total_amount = frappe.get_value("Sales Invoice", sinv, "base_grand_total")
    row.outstanding_amount = frappe.get_value("Sales Invoice", sinv, "outstanding_amount")
    row.allocated_amount = frappe.get_value("Sales Invoice", sinv, "outstanding_amount")
    
    # update unallocated amount
    payment_entry.unallocated_amount -= frappe.get_value("Sales Invoice", sinv, "outstanding_amount")
    payment_entry.camt_status = 'Verbucht'
    payment_entry.save()
    payment_entry.submit()
    
    camt_gebuchte_zahlung_update(payment_entry.camt_import)
    camt_spenden_update(payment_entry.camt_import)
    
    return

@frappe.whitelist()
def rueckzahlung(pe):
    payment_entry = frappe.get_doc("Payment Entry", pe)
    row = payment_entry.append('deductions', {})
    row.amount = payment_entry.unallocated_amount * -1
    row.account = frappe.get_value("Sektion", payment_entry.sektion_id, "zwischen_konto")
    row.cost_center = frappe.get_value("Company", payment_entry.company, "cost_center")
    payment_entry.unallocated_amount = 0
    payment_entry.camt_status = 'Verbucht'
    camt_gebuchte_zahlung_update(payment_entry.camt_import)
    payment_entry.save()
    payment_entry.submit()
    return

@frappe.whitelist()
@mit_protokoll
def als_hv_verbuchen(pe):
    payment_entry = frappe.get_doc("Payment Entry", pe)
    mitgliedschaft = payment_entry.mv_mitgliedschaft
    
    # erstelle fr
    from mvd.mvd.doctype.fakultative_rechnung.fakultative_rechnung import create_hv_fr
    fr = create_hv_fr(mitgliedschaft)
    
    # erstelle sinv aus fr
    sinv = create_unpaid_sinv(fr, 10)['sinv']
    
    # match sinv mit pe
    row = payment_entry.append('references', {})
    row.reference_doctype = "Sales Invoice"
    row.reference_name = sinv
    row.due_date = add_days(today(), 30)
    row.total_amount = frappe.get_value("Sales Invoice", sinv, "base_grand_total")
    row.outstanding_amount = frappe.get_value("Sales Invoice", sinv, "outstanding_amount")
    row.allocated_amount = frappe.get_value("Sales Invoice", sinv, "outstanding_amount")
    
    # update unallocated amount
    payment_entry.unallocated_amount -= frappe.get_value("Sales Invoice", sinv, "outstanding_amount")
    if payment_entry.unallocated_amount == 0:
        payment_entry.camt_status = 'Verbucht'
        camt_gebuchte_zahlung_update(payment_entry.camt_import)
    camt_hv_update(payment_entry.camt_import)
    payment_entry.save()
    if payment_entry.unallocated_amount == 0:
        payment_entry.submit()
    return

@frappe.whitelist()
def fr_bez_ezs(fr, datum, betrag):
    betrag = float(betrag)
    hv_sinv = create_unpaid_sinv(fr, betrag=betrag)['sinv']
    hv_sinv = frappe.get_doc("Sales Invoice", hv_sinv)
    
    customer = hv_sinv.customer
    mitgliedschaft = hv_sinv.mv_mitgliedschaft
    payment_entry_record = frappe.get_doc({
        'doctype': "Payment Entry",
        'posting_date': datum or today(),
        'party_type': 'Customer',
        'party': customer,
        'mv_mitgliedschaft': mitgliedschaft,
        'company': hv_sinv.company,
        'sektion_id': hv_sinv.sektion_id,
        'paid_from': hv_sinv.debit_to,
        'paid_amount': hv_sinv.outstanding_amount,
        'paid_to': frappe.get_value("Sektion", hv_sinv.sektion_id, "account"),
        'received_amount': hv_sinv.outstanding_amount,
        'references': [
            {
                'reference_doctype': "Sales Invoice",
                'reference_name': hv_sinv.name,
                'total_amount': hv_sinv.base_grand_total,
                'outstanding_amount': hv_sinv.outstanding_amount,
                'allocated_amount': hv_sinv.outstanding_amount
            }
        ],
        'reference_no': 'EZS-Zahlung {0}'.format(hv_sinv.name),
        'reference_date': datum or today()
    }).insert()
    
    payment_entry_record.submit()
    
    return

@frappe.whitelist()
def fr_bez_bar(fr, datum):
    fr = frappe.get_doc("Fakultative Rechnung", fr)
    mitgliedschaft = frappe.get_doc("Mitgliedschaft", fr.mv_mitgliedschaft)
    sektion = frappe.get_doc("Sektion", mitgliedschaft.sektion_id)
    company = frappe.get_doc("Company", sektion.company)
    
    if not mitgliedschaft.rg_kunde:
        customer = mitgliedschaft.kunde_mitglied
        contact = mitgliedschaft.kontakt_mitglied
        if not mitgliedschaft.rg_adresse:
            address = mitgliedschaft.adresse_mitglied
        else:
            address = mitgliedschaft.rg_adresse
    else:
        customer = mitgliedschaft.rg_kunde_mitglied
        address = mitgliedschaft.rg_adresse_mitglied
        contact = mitgliedschaft.rg_kontakt_mitglied
    
    item = [{"item_code": sektion.hv_artikel, "qty": 1, "rate": sektion.betrag_hv}]
    
    sinv = frappe.get_doc({
        "doctype": "Sales Invoice",
        "posting_date": datum or today(),
        "set_posting_time": 1,
        "ist_mitgliedschaftsrechnung": 0,
        "ist_hv_rechnung": 1 if fr.typ == 'HV' else 0,
        "ist_spenden_rechnung": 0 if fr.typ == 'HV' else 1,
        "mv_mitgliedschaft": fr.mv_mitgliedschaft,
        "company": sektion.company,
        "cost_center": company.cost_center,
        "customer": customer,
        "customer_address": address,
        "contact_person": contact,
        'mitgliedschafts_jahr': fr.bezugsjahr if fr.bezugsjahr and fr.bezugsjahr > 0 else int(getdate(today()).strftime("%Y")),
        'due_date': add_days(today(), 30),
        'debit_to': company.default_receivable_account,
        'sektions_code': str(sektion.sektion_id) or '00',
        'sektion_id': fr.sektion_id,
        "items": item,
        "inkl_hv": 0,
        "esr_reference": fr.qrr_referenz
    })
    sinv.insert(ignore_permissions=True)
    
    pos_profile = frappe.get_doc("POS Profile", sektion.pos_barzahlung)
    sinv.is_pos = 1
    sinv.pos_profile = pos_profile.name
    row = sinv.append('payments', {})
    row.mode_of_payment = pos_profile.payments[0].mode_of_payment
    row.account = pos_profile.payments[0].account
    row.type = pos_profile.payments[0].type
    row.amount = sinv.grand_total
    sinv.save(ignore_permissions=True)
    
    # submit workaround weil submit ignore_permissions=True nicht kennt
    sinv.docstatus = 1
    sinv.save(ignore_permissions=True)
    
    fr.status = 'Paid'
    fr.bezahlt_via = sinv.name
    fr.save(ignore_permissions=True)
    
    return

@frappe.whitelist()
def sinv_bez_mit_ezs_oder_bar(sinv, ezs=False, bar=False, hv=False, datum=False, betrag=False, zahlungsart=None):
    sinv = frappe.get_doc("Sales Invoice", sinv)
    betrag = float(betrag)
    if betrag > sinv.outstanding_amount:
        frappe.throw("Der Bezahlte Betrag darf die ausstehende Summe nicht überschreiten")
    terminal_payment = None
    if zahlungsart == 'Zahlungsterminal':
        if 'MV_RW' not in frappe.get_roles():
            frappe.throw("Sie haben keine Berechtigung zur Ausführung dieser Aktion.")
        sinv.check_permission('read')
        if sinv.docstatus != 1 or betrag <= 0:
            frappe.throw("Bitte wählen Sie eine gebuchte Rechnung und einen positiven Zahlungsbetrag.")
        sektion = frappe.get_doc("Sektion", sinv.sektion_id)
        pos_profile_name = sektion.pos_zahlungsterminal or sektion.pos_barzahlung
        if not pos_profile_name:
            frappe.throw("Bitte hinterlegen Sie in der Sektion ein POS-Profil für Zahlungsterminal oder Barzahlung.")
        pos_profile = frappe.get_doc("POS Profile", pos_profile_name)
        if pos_profile.company != sinv.company:
            frappe.throw("Das POS-Profil muss zur Firma der Rechnung gehören.")
        if not pos_profile.payments or not pos_profile.payments[0].mode_of_payment or not pos_profile.payments[0].account:
            frappe.throw("Bitte hinterlegen Sie im POS-Profil eine Zahlungsart mit Konto.")
        terminal_payment = pos_profile.payments[0]
    if hv:
        hv_sinv = create_unpaid_sinv(hv, betrag=10)['sinv']
    
    customer = sinv.customer
    mitgliedschaft = sinv.mv_mitgliedschaft
    mv_kunde = sinv.mv_kunde
    payment_entry_record = frappe.get_doc({
        'doctype': "Payment Entry",
        'posting_date': datum or today(),
        'party_type': 'Customer',
        'party': customer,
        'mv_mitgliedschaft': mitgliedschaft,
        'mv_kunde': mv_kunde,
        'company': sinv.company,
        'sektion_id': sinv.sektion_id,
        'paid_from': sinv.debit_to,
        'paid_amount': betrag,
        'paid_to': frappe.get_value("Sektion", sinv.sektion_id, "account"),
        'received_amount': betrag,
        'references': [
            {
                'reference_doctype': "Sales Invoice",
                'reference_name': sinv.name,
                'total_amount': sinv.base_grand_total,
                'outstanding_amount': sinv.outstanding_amount,
                'allocated_amount': betrag
            }
        ],
        'reference_no': 'Zahlung vor Ort {0}'.format(sinv.name) if bar else 'EZS-Zahlung {0}'.format(sinv.name),
        'reference_date': datum or today()
    })
    if terminal_payment:
        payment_entry_record.mode_of_payment = terminal_payment.mode_of_payment
        payment_entry_record.paid_to = terminal_payment.account
        payment_entry_record.reference_no = 'Zahlungsterminal {0}'.format(sinv.name)
    elif bar:
        # Zahlungsart fuer die Quittung festhalten (das Konto paid_to bleibt unveraendert)
        payment_entry_record.mode_of_payment = get_bar_mode_of_payment(sinv.sektion_id)
    payment_entry_record.insert()
    
    if hv:
        hv_sinv = frappe.get_doc("Sales Invoice", hv_sinv)
        hv_row = payment_entry_record.append('references', {})
        hv_row.reference_doctype = "Sales Invoice"
        hv_row.reference_name = hv_sinv.name
        hv_row.total_amount = hv_sinv.base_grand_total
        hv_row.outstanding_amount = hv_sinv.outstanding_amount
        hv_row.allocated_amount = hv_sinv.outstanding_amount
        payment_entry_record.paid_amount += hv_sinv.outstanding_amount
        payment_entry_record.received_amount += hv_sinv.outstanding_amount
        payment_entry_record.total_allocated_amount = payment_entry_record.paid_amount
        payment_entry_record.reference_no = payment_entry_record.reference_no + " & {0}".format(hv_sinv.name)
        payment_entry_record.save()
    
    payment_entry_record.submit()

def get_bar_mode_of_payment(sektion_id):
    pos_profile_name = frappe.db.get_value("Sektion", sektion_id, "pos_barzahlung")
    if pos_profile_name:
        pos_profile = frappe.get_doc("POS Profile", pos_profile_name)
        if pos_profile.payments and pos_profile.payments[0].mode_of_payment:
            return pos_profile.payments[0].mode_of_payment
    return 'Cash'

@frappe.whitelist()
@mit_protokoll
def mit_folgejahr_ausgleichen(pe):
    payment_entry = frappe.get_doc("Payment Entry", pe)
    try:
        sinv_to_copy_name = frappe.db.sql("""SELECT `name`
                                        FROM `tabSales Invoice`
                                        WHERE `mv_mitgliedschaft` = '{mitgliedschaft}'
                                        AND `ist_mitgliedschaftsrechnung` = 1
                                        AND `docstatus` = 1
                                        ORDER BY `mitgliedschafts_jahr` DESC""".format(mitgliedschaft=payment_entry.mv_mitgliedschaft), as_dict=True)[0].name
        sinv_to_copy = frappe.get_doc("Sales Invoice", sinv_to_copy_name)
        sinv = frappe.copy_doc(sinv_to_copy)
        sinv.mitgliedschafts_jahr = sinv_to_copy.mitgliedschafts_jahr + 1
        sinv.due_date = add_days(today(), 30)
        sinv.set_posting_time = 1
        sinv.posting_date = today()
        sinv.payment_schedule = []
        sinv.naming_series = 'R-.{sektions_code}.#####'
        sinv.rechnungs_jahresversand = None
        sinv.renaming_series = None
        sinv.insert()
        
        sinv.submit()
        
        # match sinv mit pe
        allocated_amount = payment_entry.unallocated_amount if payment_entry.unallocated_amount <= sinv.outstanding_amount else sinv.outstanding_amount
        row = payment_entry.append('references', {})
        row.reference_doctype = "Sales Invoice"
        row.reference_name = sinv.name
        row.due_date = add_days(today(), 30)
        row.total_amount = sinv.base_grand_total
        row.outstanding_amount = sinv.outstanding_amount
        row.allocated_amount = allocated_amount
        
        # update unallocated amount
        payment_entry.unallocated_amount -= allocated_amount
        if payment_entry.unallocated_amount == 0:
            payment_entry.camt_status = 'Verbucht'
            camt_gebuchte_zahlung_update(payment_entry.camt_import)
        
        payment_entry.save()
        
        if payment_entry.unallocated_amount == 0:
            payment_entry.submit()
    except:
        frappe.throw("Dieses Mitglied besitzt noch keine Rechnung.<br>Bitte erstellen Sie manuell eine Initial-Rechnung")
    
    return

@frappe.whitelist()
def reopen_payment_as_admin(pe):
    frappe.db.sql("""UPDATE `tabPayment Entry` SET `docstatus` = 0 WHERE `name` = '{pe}'""".format(pe=pe), as_list=True)
    return

@frappe.whitelist()
def reopen_sinv_as_admin(sinv):
    frappe.db.sql("""UPDATE `tabSales Invoice` SET `docstatus` = 0 WHERE `name` = '{sinv}'""".format(sinv=sinv), as_list=True)
    return

@frappe.whitelist()
@mit_protokoll
def kulanz_ausgleich(pe):
    payment_entry = frappe.get_doc("Payment Entry", pe)
    pe = frappe.copy_doc(payment_entry)
    pe.reference_no = 'Kulanzausgleich {0}'.format(payment_entry.name)
    pe.paid_to = frappe.get_value("Sektion", pe.sektion_id, "kulanz_konto")
    
    new_payment = 0
    for sinv in pe.references:
        if sinv.outstanding_amount > sinv.allocated_amount:
            outstanding_amount = frappe.get_value("Sales Invoice", sinv.reference_name, "outstanding_amount")
            if outstanding_amount > 0:
                new_payment += outstanding_amount
                sinv.allocated_amount = outstanding_amount
                sinv.outstanding_amount = outstanding_amount
    if new_payment > 0:
        pe.paid_amount = new_payment
        pe.difference_amount = 0
        pe.base_received_amount = new_payment
        pe.received_amount = new_payment
        pe.insert()
        pe.save()
        pe.submit()
        payment_entry.add_comment('Comment', text='Kulanzausgleich erfolgte mittels {0}'.format(pe.name))
        return
    else:
        frappe.throw("Die Rechnung wurde bereits andersweitig beglichen!")

@frappe.whitelist()
def reset_camt(camt):
    from mvd.mvd.doctype.camt_import.reset_jobs import starten
    return starten(camt)

def erstelle_zahlung(date, to_account, received_amount, transaction_id, remarks, company, sektion, qrr, camt_import, nachladen=False):
    """
    Diese Funktion erzeugt einen Payment Entry, insofern noch kein Payment Entry mit der selben Transaktions-ID der Bank vorhanden ist
    Firma, Sektion und Bankkonto werden aus dem CAMT-Import übernommen
    """
    # get default customer
    customer = get_default_customer(sektion)
    mitgliedschaft = None
    mv_kunde = None
    payment_match_status = 'Nicht zugewiesen'
    
    # erstelle Zahlung wenn noch nicht vorhanden
    if not frappe.db.exists('Payment Entry', {'reference_no': transaction_id}):
        # create new payment entry
        new_payment_entry = frappe.get_doc({'doctype': 'Payment Entry'})
        new_payment_entry.payment_type = "Receive"
        new_payment_entry.party_type = "Customer"
        new_payment_entry.party = customer
        new_payment_entry.sektion_id = sektion
        new_payment_entry.company = company
        # date is in DD.MM.YYYY
        new_payment_entry.posting_date = date
        new_payment_entry.paid_to = to_account
        new_payment_entry.received_amount = received_amount
        new_payment_entry.paid_amount = received_amount
        new_payment_entry.camt_amount = received_amount
        new_payment_entry.reference_no = transaction_id
        new_payment_entry.reference_date = date
        new_payment_entry.remarks = remarks
        new_payment_entry.remarks_clone = remarks
        new_payment_entry.esr_reference = qrr
        new_payment_entry.camt_import = camt_import
        new_payment_entry.mv_mitgliedschaft = mitgliedschaft
        new_payment_entry.mv_kunde = mv_kunde
        new_payment_entry.camt_status = payment_match_status
        
        inserted_payment_entry = new_payment_entry.insert()
        
        # erfasse eingelesene Zahlung in CAMT-Import
        erfasse_eingelesene_zahlungen(qrr, transaction_id, date, received_amount, camt_import)
        if nachladen:
            bereinige_nachgeladene_zahlung(camt_import, transaction_id)
        return
    else:
        # erfasse nicht eingelesene Zahlung in CAMT-Import
        if not nachladen:
            erfasse_nicht_eingelesene_zahlungen(qrr, transaction_id, date, received_amount, camt_import)
        return
