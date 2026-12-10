// Copyright (c) 2026, libracore and contributors
// For license information, please see license.txt
/* eslint-disable */

// Ausgewertet werden immer ganze Kalenderwochen, massgebend ist das Publikationsdatum des RSV-Mandats
frappe.query_reports["RSV VA Vergabe"] = {
    "filters": [
        {
            "fieldname": "von",
            "label": __("Publikation von"),
            "fieldtype": "Date",
            "default": frappe.datetime.add_days(frappe.datetime.get_today(), -49),
            "reqd": 1
        },
        {
            "fieldname": "bis",
            "label": __("Publikation bis"),
            "fieldtype": "Date",
            "default": frappe.datetime.get_today(),
            "reqd": 1
        }
    ],
    // Ohne Suchfelder unter den Spaltentiteln
    "get_datatable_options": function(options) {
        options.inlineFilters = false;
        return options;
    }
};
