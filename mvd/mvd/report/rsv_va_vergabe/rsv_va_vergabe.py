# -*- coding: utf-8 -*-
# Copyright (c) 2026, libracore and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import add_days, cint, getdate
from mvd.mvd.doctype.rsvmandat.rsvmandat import get_va_from_user

def execute(filters=None):
    filters = frappe._dict(filters or {})
    if not filters.von or not filters.bis:
        return [], []

    von, bis = getdate(filters.von), getdate(filters.bis)
    if von > bis:
        frappe.throw(_("«Von» darf nicht nach «Bis» liegen."))

    # Immer ganze Kalenderwochen (Montag bis Sonntag) auswerten
    von = add_days(von, -von.weekday())
    bis = add_days(bis, 6 - bis.weekday())

    wochen = get_wochen(von, bis)
    return get_columns(wochen), get_data(von, bis, wochen)

def get_wochen(von, bis):
    # Liste von (ISO-Jahr, ISO-Woche), auch für Wochen ohne Ausschreibung
    wochen = []
    montag = von
    while montag <= bis:
        wochen.append(tuple(montag.isocalendar())[:2])
        montag = add_days(montag, 7)
    return wochen

def get_fieldname(woche, wert):
    return "kw_{0}_{1}_{2}".format(woche[0], woche[1], wert)

def get_columns(wochen):
    columns = [{"label": _("Anwält*in"), "fieldname": "anwalt", "fieldtype": "Data", "width": 220}]

    mehrere_jahre = len(set(jahr for jahr, kw in wochen)) > 1
    for woche in wochen:
        titel = "KW{0}/{1}".format(woche[1], woche[0]) if mehrere_jahre else "KW{0}".format(woche[1])
        columns.append({"label": "{0} {1}".format(titel, _("Gem.")), "fieldname": get_fieldname(woche, "gem"), "fieldtype": "Int", "width": 120})
        columns.append({"label": "{0} {1}".format(titel, _("Übern.")), "fieldname": get_fieldname(woche, "uebern"), "fieldtype": "Int", "width": 120})

    columns.append({"label": _("Total Gem."), "fieldname": "total_gem", "fieldtype": "Int", "width": 120})
    columns.append({"label": _("Total Übern."), "fieldname": "total_uebern", "fieldtype": "Int", "width": 120})
    return columns

def get_data(von, bis, wochen):
    # Gemeldet = Zeile in «VA Vergabe Anwalt», übernommen = Zeile mit «Zugewiesen».
    # Die Kalenderwoche kommt vom Publikationsdatum: Der Zeitpunkt der Meldung wird nicht gespeichert
    meldungen = frappe.db.sql(
        """
            SELECT
                `v`.`va_user`,
                `m`.`name` AS `mandat`,
                `m`.`publikation_per`,
                MAX(`v`.`assigned`) AS `assigned`
            FROM `tabVA Vergabe TBL` AS `v`
            INNER JOIN `tabRSVMandat` AS `m` ON `m`.`name` = `v`.`parent`
            WHERE `v`.`parenttype` = 'RSVMandat'
            AND `m`.`publikation_per` BETWEEN %(von)s AND %(bis)s
            AND EXISTS (
                SELECT 1
                FROM `tabRSVMitglied` AS `mi`
                WHERE `mi`.`rsvmandat` = `m`.`name`
                AND IFNULL(`mi`.`status`, '') != 'Gelöscht'
            )
            GROUP BY `v`.`va_user`, `m`.`name`, `m`.`publikation_per`
        """,
        {"von": von, "bis": bis},
        as_dict=True
    )

    # Mehrere User können zur gleichen Anwält*in gehören: pro Anwält*in zählt ein Mandat nur einmal
    namen = {}
    anwaelte = {}
    for meldung in meldungen:
        user = meldung.va_user
        if user not in namen:
            namen[user] = get_va_from_user(user) or frappe.db.get_value("User", user, "full_name") or user
        mandate = anwaelte.setdefault(namen[user], {})
        woche = tuple(getdate(meldung.publikation_per).isocalendar())[:2]
        bisher = mandate.get(meldung.mandat, (woche, 0))
        mandate[meldung.mandat] = (woche, max(bisher[1], cint(meldung.assigned)))

    data = []
    for anwalt in sorted(anwaelte, key=lambda name: name.lower()):
        row = {"anwalt": anwalt, "total_gem": 0, "total_uebern": 0}
        for woche in wochen:
            row[get_fieldname(woche, "gem")] = 0
            row[get_fieldname(woche, "uebern")] = 0
        for woche, assigned in anwaelte[anwalt].values():
            row[get_fieldname(woche, "gem")] += 1
            row[get_fieldname(woche, "uebern")] += assigned
            row["total_gem"] += 1
            row["total_uebern"] += assigned
        data.append(row)

    return data
