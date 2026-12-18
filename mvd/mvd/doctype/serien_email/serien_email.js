// Copyright (c) 2023, libracore and contributors
// For license information, please see license.txt

frappe.ui.form.on('Serien Email', {
    refresh: function(frm) {
        // filter for template link field
        cur_frm.fields_dict['template'].get_query = function(doc) {
             return {
                 filters: {
                     "e_mail_vorlage": 1,
                     "sektion_id": cur_frm.doc.sektion_id
                 }
             }
        }
        
        show_absender(frm);
        
        if (!frm.is_new()) {
            frm.add_custom_button(__("Test-E-Mail senden"), function() {
                send_test_mail(frm);
            });
        }

        if (cur_frm.doc.docstatus == 1) {
            if (cur_frm.doc.status == 'New') {
                frm.add_custom_button(__("Starte Versand"), function() {
                    cur_frm.set_value("status", "Sending").then(() => {
                        cur_frm.save_or_update();
                    });
                }).addClass("btn-warning")
            }
            if (cur_frm.doc.status == 'Sending') {
                frm.add_custom_button(__("Stoppe Versand"), function() {
                    cur_frm.set_value("status", "Cancelled").then(() => {
                        cur_frm.save_or_update();
                    });
                }).addClass("btn-danger")
            }
            if (cur_frm.doc.status == 'Cancelled') {
                frm.add_custom_button(__("Versand Neustart"), function() {
                    cur_frm.set_value("status", "Sending").then(() => {
                        cur_frm.save_or_update();
                    });
                }).addClass("btn-danger")
            }
        }
        
        if (cur_frm.doc.docstatus == 0) {
            frm.add_custom_button(__("Entferne Mitglieder ohne gültige E-Mailadresse"), function() {
                var empfaenger = cur_frm.doc.empfaenger;
                var to_removed = []
                
                // check wich to remove
                empfaenger.forEach(function(entry) {
                   if (entry.status == 'E-Mail missing') {
                       to_removed.unshift(entry.idx);
                   }
                });
                
                // remove
                to_removed.forEach(function(entry) {
                   cur_frm.doc.empfaenger.splice(entry-1, 1);
                });
                cur_frm.refresh_field('empfaenger');
                
                // reset idx
                var idx_loop = 1;
                empfaenger.forEach(function(entry) {
                   entry.idx = idx_loop;
                   idx_loop += 1;
                });
                cur_frm.refresh_field('empfaenger');
            })
        }
    },
    sektion_id: function(frm) {
        show_absender(frm);
    }
});

frappe.ui.form.on("Serien Email Empfaenger", "email", function(frm, cdt, cdn) {
    var empfaenger = locals[cdt][cdn];
    empfaenger.status = 'Manuelle E-Mail';
    cur_frm.refresh_field('empfaenger');
});

function send_test_mail(frm) {
    if (frm.is_dirty()) {
        frappe.msgprint(__("Bitte den Datensatz zuerst speichern."));
        return;
    }
    var erste_mitgliedschaft = (frm.doc.empfaenger || []).length > 0 ? frm.doc.empfaenger[0].mv_mitgliedschaft : '';
    var d = new frappe.ui.Dialog({
        'title': __('Test-E-Mail senden'),
        'fields': [
            {'fieldname': 'email', 'fieldtype': 'Data', 'options': 'Email', 'label': __('E-Mail-Adresse'), 'reqd': 1, 'default': frappe.boot.user.email || frappe.session.user},
            {'fieldname': 'mv_mitgliedschaft', 'fieldtype': 'Link', 'options': 'Mitgliedschaft', 'label': __('Platzhalter mit Daten von'), 'default': erste_mitgliedschaft,
             'description': __('Die Platzhalter im Text werden mit den Daten dieser Mitgliedschaft ersetzt. Betreff beginnt mit «[TEST]».')}
        ],
        'primary_action_label': __('Senden'),
        'primary_action': function(values) {
            d.hide();
            frappe.call({
                method: "mvd.mvd.doctype.serien_email.serien_email.send_test_mail",
                args: {
                    'serien_email': frm.doc.name,
                    'email': values.email,
                    'mv_mitgliedschaft': values.mv_mitgliedschaft
                },
                freeze: true,
                freeze_message: __("Sende Test-E-Mail..."),
                callback: function(r) {
                    if (r.message) {
                        frappe.show_alert({message: __("Test-E-Mail an {0} gesendet", [r.message]), indicator: 'green'});
                    }
                }
            });
        }
    });
    d.show();
}

function show_absender(frm) {
    // Absender-Adresse der Sektion oben im Formular anzeigen
    if (!frm.doc.sektion_id) {
        frm.set_intro("");
        return;
    }
    frappe.call({
        method: "mvd.mvd.doctype.serien_email.serien_email.get_absender",
        args: {
            'sektion_id': frm.doc.sektion_id
        },
        callback: function(r) {
            if (!r.message) { return; }
            var esc = function(txt) { return $('<div>').text(txt).html(); };
            frm.set_intro("");
            if (r.message.adresse) {
                var absender = r.message.name ? esc(r.message.name) + ' &lt;' + esc(r.message.adresse) + '&gt;' : esc(r.message.adresse);
                frm.set_intro(__('Absender: {0}', [absender]), 'blue');
            } else {
                frm.set_intro(__('Für die Sektion {0} ist keine Absender-Adresse für Serien-E-Mails hinterlegt.', [esc(frm.doc.sektion_id)]), 'red');
            }
        }
    });
}
