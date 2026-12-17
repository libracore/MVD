// Copyright (c) 2026, libracore and contributors
// For license information, please see license.txt

frappe.ui.form.on('Siedlungsfall', {
    refresh: function(frm) {
        // Serien E-Mail an die Mitgliedschaften des Falls (#2320); vor «Mitgliedschaften laden» einfügen, damit links davon
        if (!frm.is_new() && (frm.doc.mitgliedschaften || []).length > 0 && frappe.user.has_role("MV_MA")) {
            frm.add_custom_button(__("Serien E-Mail erstellen"), function() {
                if (frm.is_dirty()) {
                    frappe.msgprint(__("Bitte den Siedlungsfall zuerst speichern."));
                    return;
                }
                frappe.prompt([
                    {'fieldname': 'versandart', 'fieldtype': 'Select', 'label': __('Wie möchtest du die E-Mail verschicken?'), 'reqd': 1,
                     'options': ['Serien-E-Mail', 'Adressen anzeigen (für BCC)'].join("\n"), 'default': 'Serien-E-Mail',
                     'description': __('Serien-E-Mail wird empfohlen. BCC ist bei mehr als 50 E-Mail-Adressen nicht empfohlen.')}
                ],
                function(values) {
                    if (values.versandart == 'Serien-E-Mail') {
                        siedlungsfall_create_serien_email(frm);
                    } else {
                        siedlungsfall_show_email_adressen(frm);
                    }
                },
                __('Serien E-Mail erstellen'),
                __('Weiter'));
            });
        }
        if (cur_frm.doc.siedlung) {
            frm.add_custom_button(__("Mitgliedschaften laden"), function() {
                frm.call("get_mitgliedschaften", {'manually': 1}, (r) => {
                    cur_frm.reload_doc();
                    frappe.show_alert({message:__("Die betroffenen Mitgliedschaften wurden geladen"), indicator:'green'});
                });
            });
            // Lade Übersicht für die Siedlungsadressen
            frappe.call({
                method: "mvd.mvd.doctype.siedlungsfall.siedlungsfall.get_siedlungsadressen_html",
                args:{
                        'siedlung': cur_frm.doc.siedlung
                },
                callback: function(r)
                {
                    cur_frm.set_df_property('siedlungsadressen','options', r.message);
                }
            });
        }
    },
    open_legacy_path: function(frm) {
        window.open(cur_frm.doc.pfad_legacy, '_blank');
    }
});

function siedlungsfall_create_serien_email(frm) {
    frappe.call({
        method: "mvd.mvd.doctype.siedlungsfall.siedlungsfall.create_serien_email",
        args: {
            'siedlungsfall': frm.doc.name
        },
        freeze: true,
        freeze_message: __("Erstelle Serien E-Mail Datensatz..."),
        callback: function(r) {
            if (r.message) {
                frappe.set_route("Form", "Serien Email", r.message);
            }
        }
    });
}

function siedlungsfall_show_email_adressen(frm) {
    frappe.call({
        method: "mvd.mvd.doctype.siedlungsfall.siedlungsfall.get_email_adressen",
        args: {
            'siedlungsfall': frm.doc.name
        },
        callback: function(r) {
            if (!r.message) { return; }
            var adressen = r.message.adressen || [];
            var ohne_email = r.message.ohne_email || [];
            var esc = function(txt) { return $('<div>').text(txt).html(); };
            var clip_text = adressen.join("; ");

            var html = '';
            if (adressen.length > 50) {
                html += '<div class="alert alert-warning">' + __('{0} Adressen: Für so viele Empfänger*innen wird die Serien-E-Mail empfohlen.', [adressen.length]) + '</div>';
            }
            html += '<p><b>' + __('{0} E-Mail-Adressen', [adressen.length]) + '</b> ' + __('(durch Strichpunkt getrennt in der Zwischenablage, zum Einfügen ins BCC-Feld)') + '</p>';
            html += '<ul style="max-height: 300px; overflow-y: auto;">';
            adressen.forEach(function(a) { html += '<li>' + esc(a) + '</li>'; });
            html += '</ul>';
            if (ohne_email.length > 0) {
                html += '<p><b>' + __('Ohne E-Mail-Adresse ({0})', [ohne_email.length]) + '</b></p><ul>';
                ohne_email.forEach(function(m) { html += '<li>' + esc(m) + '</li>'; });
                html += '</ul>';
            }

            var d = new frappe.ui.Dialog({
                'title': __('E-Mail-Adressen für BCC'),
                'fields': [{'fieldname': 'liste', 'fieldtype': 'HTML'}],
                'primary_action_label': __('Erneut kopieren'),
                'primary_action': function() {
                    siedlungsfall_copy_to_clipboard(clip_text, d);
                }
            });
            d.fields_dict.liste.$wrapper.html(html);
            d.show();
            if (adressen.length > 0) {
                siedlungsfall_copy_to_clipboard(clip_text, d);
            }
        }
    });
}

function siedlungsfall_copy_to_clipboard(text, dialog) {
    var ok = function() {
        frappe.show_alert({message: __("E-Mail-Adressen in die Zwischenablage kopiert"), indicator: 'green'});
    };
    var fallback = function() {
        // Textfeld im Dialog (nicht im body), sonst fängt der Modal-Fokus die Auswahl ab
        var $ta = $('<textarea style="position: absolute; left: -9999px;"></textarea>').val(text).appendTo(dialog.$wrapper.find('.modal-body'));
        $ta[0].select();
        var success = false;
        try { success = document.execCommand("copy"); } catch (e) { success = false; }
        $ta.remove();
        if (success) {
            ok();
        } else {
            frappe.show_alert({message: __("Kopieren nicht möglich, bitte «Erneut kopieren» klicken"), indicator: 'orange'});
        }
    };
    if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(ok, fallback);
    } else {
        fallback();
    }
}
