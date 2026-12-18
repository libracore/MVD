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
    // Ohne Suchfelder unter den Spaltentiteln und ohne Zeilennummer, damit die Namensspalte die erste ist
    "get_datatable_options": function(options) {
        options.inlineFilters = false;
        options.serialNoColumn = false;
        return options;
    },
    // Namensspalte bleibt beim horizontalen Scrollen links stehen
    "after_datatable_render": function(datatable) {
        rsv_va_vergabe_sticky_style();
        datatable.wrapper.classList.add("rsv-va-sticky");
        if (!datatable._rsv_sticky) {
            datatable._rsv_sticky = true;
            datatable.bodyScrollable.addEventListener("scroll", function() {
                rsv_va_vergabe_fix_header(datatable);
            });
        }
        rsv_va_vergabe_fix_header(datatable);
    }
};

function rsv_va_vergabe_sticky_style() {
    if (document.getElementById("rsv-va-vergabe-sticky")) {
        return;
    }
    let style = document.createElement("style");
    style.id = "rsv-va-vergabe-sticky";
    style.textContent = `
        .rsv-va-sticky .dt-scrollable .dt-cell--col-0 {
            position: sticky;
            left: 0;
            z-index: 2;
            background-color: var(--dt-cell-bg, #fff);
        }
        .rsv-va-sticky .dt-header .dt-cell--col-0 {
            position: relative;
            z-index: 3;
            background-color: var(--dt-header-cell-bg, #fff);
        }
    `;
    document.head.appendChild(style);
}

// Der Header wird von der DataTable per translateX verschoben, die erste Zelle wird zurückgeschoben
function rsv_va_vergabe_fix_header(datatable) {
    let left = datatable.bodyScrollable.scrollLeft;
    datatable.header.querySelectorAll(".dt-cell--col-0").forEach(function(cell) {
        cell.style.transform = "translateX(" + left + "px)";
    });
}
