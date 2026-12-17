# -*- coding: utf-8 -*-
# Copyright (c) 2026, libracore and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
import datetime
from frappe.utils.data import today
from frappe.utils import escape_html

class Siedlungsfall(Document):
    def before_insert(self):
        if not self.flags.from_import:
            self.get_mitgliedschaften()
            self.creation_date = today()
    
    def get_mitgliedschaften(self, manually=False):
        # Nur Mitgliedschaften der eigenen Sektion laden (#2319)
        if not self.siedlung or not self.sektion_id: return

        if manually: self.mitgliedschaften = []

        affected_adr_egaids = frappe.db.sql(
            """
                SELECT `adr_egaid`
                FROM `tabZugehoerige Gebaeude`
                WHERE `parent` = %(siedlung)s
                AND IFNULL(`adr_egaid`, '') != ''
            """,
            {"siedlung": self.siedlung},
            as_dict=True
        )

        for affected_adr_egaid in affected_adr_egaids:
            mitgliedschaften = frappe.db.sql(
                """
                    SELECT
                        `name`,
                        `mitglied_nr`,
                        `eintrittsdatum`,
                        `vorname_1`,
                        `nachname_1`
                    FROM `tabMitgliedschaft`
                    WHERE `adr_egaid` = %(adr_egaid)s
                    AND `sektion_id` = %(sektion)s
                    AND `status_c` != 'Inaktiv'
                """,
                {"adr_egaid": affected_adr_egaid.adr_egaid, "sektion": self.sektion_id},
                as_dict=True
            )

            for mitgliedschaft in mitgliedschaften:
                mitgl_row = self.append("mitgliedschaften", {})
                mitgl_row.mv_mitgliedschaft = mitgliedschaft.name
                mitgl_row.mitglied_nr = mitgliedschaft.mitglied_nr
                mitgl_row.mitglied_name = "{0} {1}".format(mitgliedschaft.vorname_1, mitgliedschaft.nachname_1)
                mitgl_row.letzte_beratung = get_letzte_beratung(mitgliedschaft.name)
                mitgl_row.letztes_mandat = get_letztes_mandat(mitgliedschaft.name)
                mitgl_row.eintrittsdatum = mitgliedschaft.eintrittsdatum

        if manually:
            self.save()

def get_letzte_beratung(mitglied):
    beratungen = frappe.db.sql(
        """
            SELECT
                `start_date`,
                `beratungskategorie`
            FROM `tabBeratung`
            WHERE `mv_mitgliedschaft` = %s
            ORDER BY `start_date` DESC
            LIMIT 1
        """,
        (mitglied,),
        as_dict=True
    )

    if beratungen:
        beratung = beratungen[0]

        datum = (
            beratung.start_date.strftime("%d.%m.%Y")
            if beratung.start_date
            else "-"
        )

        return "{0}, {1}".format(
            datum,
            beratung.beratungskategorie or "-"
        )

    return ""

def get_letztes_mandat(mitglied):
    rsv_mitglieder = frappe.db.sql(
            """
                SELECT
                    `name`,
                    `creation`,
                    `status`
                FROM `tabRSVMitglied`
                WHERE `mv_mitgliedschaft` = '{0}'
                AND IFNULL(`status`, '') != 'Gelöscht'
                ORDER BY `creation` DESC
                LIMIT 1
            """.format(mitglied),
            as_dict=True
        )
    
    if len(rsv_mitglieder) > 0:
        themen = frappe.db.sql(
            """
                SELECT `thema`
                FROM `tabRSV Thema MultiTable`
                WHERE `parent` = '{0}'
            """.format(rsv_mitglieder[0].name),
            as_dict=True
        )
        thema = '-'
        if len(themen):
            thema = themen[0].thema
        
        return "{0}, {1}, {2}".format(format_date(rsv_mitglieder[0].creation), thema, rsv_mitglieder[0].status)
    
    return ""

def format_date(value):
    """Gibt ein Datum/einen Zeitstempel als dd.mm.yyyy zurück.

    Ohne datetime.fromisoformat: >= py 3.7,
    
    Akzeptiert date/datetime oder einen ISO-String (YYYY-MM-DD...).
    KEIN dateutil/getdate auf Strings: "01.09.2026" = als 9. Januar,
    weil dateutil Monat-zuerst interpretiert ?!!?
    """
    if not value:
        return "-"
    if isinstance(value, (datetime.date, datetime.datetime)):
        date = value
    else:
        try:
            date = datetime.datetime.strptime(str(value)[:10], "%Y-%m-%d")
        except ValueError:
            return "-"
    if date.year < 1900:
        # 0001-01-01 = "leeres" Datum in MariaDB/Frappe
        return "-"
    return date.strftime("%d.%m.%Y")

def update_mitglied_in_siedlungsfall(mitglied):
    affected_rows = frappe.db.sql(
        """
            SELECT `name`
            FROM `tabSiedlungsfall Mitgliedschaften`
            WHERE `mv_mitgliedschaft` = '{0}'
        """.format(mitglied),
        as_dict=True
    )

    if len(affected_rows) > 0:
        letzte_beratung_string = get_letzte_beratung(mitglied)
        letztes_mandat_string = get_letztes_mandat(mitglied)

        for affected_row in affected_rows:
            frappe.db.sql(
                """
                    UPDATE `tabSiedlungsfall Mitgliedschaften`
                    SET
                        `letzte_beratung` = '{letzte_beratung}',
                        `letztes_mandat` = '{letztes_mandat}'
                    WHERE `name` = '{id}'
                """.format(
                    id=affected_row.name,
                    letzte_beratung=letzte_beratung_string,
                    letztes_mandat=letztes_mandat_string
                )
            )
        frappe.db.commit()
    return

@frappe.whitelist()
def get_siedlungsadressen_html(siedlung):
    """Adressliste einer Siedlung als klickbare Zeilen (siehe .mvd-list in mvd.css)."""
    siedlung_doc = frappe.get_doc("Siedlung", siedlung)

    # Gleicher Zeilenaufbau wie die RSV-Mitglieder-Liste: Schluessel, Haupt-
    # angabe, Zusatz. Ohne ADR_EGAID gibt es kein Ziel - dann keine Zeile,
    # die faelschlich nach Link aussieht.
    row_template = """
            <{tag} class="mvd-list-row"{href}>
                <span class="mvd-list-cell mvd-list-id">{adr_egaid}</span>
                <span class="mvd-list-cell mvd-list-main" title="{strasse}">{strasse}</span>
                <span class="mvd-list-cell mvd-list-sub" title="{ort}">{ort}</span>
            </{tag}>
    """

    rows = []

    for siedlungsadresse in siedlung_doc.zugehoerige_gebaeude:
        adr_egaid = siedlungsadresse.get("adr_egaid") or ""

        strasse = " ".join([p for p in [siedlungsadresse.get("stn_label"),
                                        siedlungsadresse.get("adr_number")] if p]) or "-"
        ort = " ".join([p for p in [siedlungsadresse.get("plz"),
                                    siedlungsadresse.get("wohnort")] if p]) or "-"

        rows.append(
            row_template.format(
                tag="a" if adr_egaid else "div",
                href=' href="/desk#Form/Amtliches Gebaeudeverzeichnis/{0}"'.format(
                    escape_html(adr_egaid)) if adr_egaid else "",
                adr_egaid=escape_html(adr_egaid or "-"),
                strasse=escape_html(strasse),
                ort=escape_html(ort)
            )
        )

    if not rows:
        rows.append("""<div class="mvd-list-empty">Keine Adressen hinterlegt.</div>""")

    return """
        <div class="mvd-list">
        {rows}
        </div>
    """.format(rows="".join(rows))

def get_empfaenger(siedlungsfall):
    """Aktive Mitgliedschaften des Siedlungsfalls als Empfänger*innen (#2320).

    Liest serverseitig aus dem gespeicherten Fall, prüft Rolle und Leserecht und
    filtert nochmals auf die Sektion des Falls und ohne Status «Inaktiv».
    Gibt (fall, empfaenger) zurück.
    """
    if "MV_MA" not in frappe.get_roles():
        frappe.throw("Sie haben keine Berechtigung zur Ausführung dieser Aktion.", frappe.PermissionError)

    fall = frappe.get_doc("Siedlungsfall", siedlungsfall)
    if not frappe.has_permission("Siedlungsfall", "read", fall):
        frappe.throw("Sie haben keine Berechtigung zur Ausführung dieser Aktion.", frappe.PermissionError)

    mitgliedschaften = [row.mv_mitgliedschaft for row in fall.mitgliedschaften if row.mv_mitgliedschaft]
    if not mitgliedschaften or not fall.sektion_id:
        frappe.throw("Dieser Siedlungsfall hat keine Mitgliedschaften.")

    empfaenger = frappe.db.sql(
        """
            SELECT DISTINCT
                `name` AS `mv_mitgliedschaft`,
                `mitglied_nr`,
                `vorname_1` AS `vorname`,
                `nachname_1` AS `nachname`,
                `e_mail_1` AS `email`,
                CASE
                    WHEN IFNULL(`e_mail_1`, '') NOT IN ('', 'None') THEN 'Open'
                    ELSE 'E-Mail missing'
                END AS `status`
            FROM `tabMitgliedschaft`
            WHERE `name` IN %(mitgliedschaften)s
            AND `sektion_id` = %(sektion)s
            AND `status_c` != 'Inaktiv'
            ORDER BY `nachname_1`, `vorname_1`
        """,
        {"mitgliedschaften": tuple(mitgliedschaften), "sektion": fall.sektion_id},
        as_dict=True
    )
    if not empfaenger:
        frappe.throw("Dieser Siedlungsfall hat keine aktiven Mitgliedschaften.")

    return fall, empfaenger

@frappe.whitelist()
def create_serien_email(siedlungsfall):
    """Serien Email mit den Mitgliedschaften des Siedlungsfalls als Empfänger*innen anlegen (#2320)."""
    fall, empfaenger = get_empfaenger(siedlungsfall)

    serien_email = frappe.get_doc({
        "doctype": "Serien Email",
        "sektion_id": fall.sektion_id,
        "title": "Siedlungsfall {0} – {1}".format(fall.name, frappe.utils.now().split(".")[0]),
        "empfaenger": empfaenger
    })
    serien_email.flags.ignore_validate = True
    serien_email.insert(ignore_permissions=True)
    return serien_email.name

@frappe.whitelist()
def get_email_adressen(siedlungsfall):
    """E-Mail-Adressen der Mitgliedschaften des Siedlungsfalls (für BCC) plus Mitgliedschaften ohne Adresse (#2320)."""
    fall, empfaenger = get_empfaenger(siedlungsfall)

    adressen = []
    ohne_email = []
    for e in empfaenger:
        if e.status == 'Open':
            email = e.email.strip()
            if email.lower() not in [a.lower() for a in adressen]:
                adressen.append(email)
        else:
            ohne_email.append("{0} {1} {2}".format(e.mitglied_nr or "", e.vorname or "", e.nachname or "").strip())

    return {"adressen": adressen, "ohne_email": ohne_email}
