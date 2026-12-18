// Copyright (c) 2021-2026, libracore AG and contributors
// For license information, please see license.txt

// add links to MVD wiki
frappe.provide('frappe.help.help_links');
frappe.call({
    method: 'mvd.mvd.doctype.mv_help_links.mv_help_links.get_help_links',
    callback: function(r) {
        if(r.message) {
            var links = r.message;
            for (var i = 0; i < links.length; i++) {
                frappe.help.help_links['List/' + links[i].doctype_link] = [
                    { label: links[i].label, url: links[i].url },
                ];
                frappe.help.help_links['Form/' + links[i].doctype_link] = [
                    { label: links[i].label, url: links[i].url },
                ];
                frappe.help.help_links['Tree/' + links[i].doctype_link] = [
                    { label: links[i].label, url: links[i].url },
                ];
            }
        } 
    }
});

// Redirect to VBZ after login, reset user default and set navbar color to red if test
$(document).ready(function() {
    // reset user company default
    //frappe.defaults.set_user_default_local("Company", '');
    
    // mark navbar in specific colour
    setTimeout(function(){
        var navbars = document.getElementsByClassName("navbar");
        if (navbars.length > 0) {
            if ((window.location.hostname.includes("test-libracore")) || (window.location.hostname.includes("localhost")) || (window.location.hostname.includes("192.168.0.18")) || (window.location.hostname.includes("dev-libracore"))) {
                navbars[0].style.backgroundColor = "#B0473A";
            }
        }
    }, 2000);
    
    // redirect from desk to vbz
    if(frappe._cur_route==""||frappe._cur_route=="#") {
        if (frappe.user.has_role('MV_ERB')&&!frappe.user.has_role('System Manager')) {
            window.location.href = "#vbz_beratung_termine";
        } else {
            window.location.href = "#vbz";
        }
    }
    
    // Set Keyboard-Shortcut to open Textvorlagen
    frappe.ui.keys.on('shift+ctrl+k', () => {
        new mvd_dialoge.open_text_und_dokumentenvorlagen();
    });
});

// Redirect to VBZ after click on Navbar Desk Shortcut
$(document).on('click','#navbar-breadcrumbs a, a.navbar-home',function(event){
    event.preventDefault();
    var navURL = event.currentTarget.href;
    if(navURL.endsWith("#")) {
        if (frappe._cur_route != "#vbz") {
            if (frappe.user.has_role('MV_ERB')&&!frappe.user.has_role('System Manager')) {
                navURL += "vbz_beratung_termine";
            } else {
                navURL += "vbz";
            }
        } else {
            navURL = frappe._cur_route
        }
    }
    if (!!cur_frm) {
        if (['Mitgliedschaft', 'Termin'].includes(cur_frm.doctype)) {
            if (cur_frm.is_dirty()&&frappe._cur_route.includes("Form")) {
                var confirm_message = 'Diese Mitgliedschaft besitzt ungespeicherte Änderungen,<br>möchten Sie die Mitgliedschaft trotzdem verlassen?';
                if (cur_frm.doctype == "Termin") {
                    confirm_message = 'Dieser Termin besitzt ungespeicherte Änderungen,<br>möchten Sie den Termin trotzdem verlassen?';
                }
                frappe.confirm(confirm_message,
                () => {
                    if(navURL.endsWith("vbz")) {
                        if (frappe._cur_route != "#vbz") {
                            frappe.dom.freeze('Lade Verarbeitungszentrale...');
                        }
                        window.location.href = navURL;
                    } else {
                        window.location.href = navURL;
                    }
                }, () => {
                    // No
                })
            } else {
                if(navURL.endsWith("vbz")) {
                    if (frappe._cur_route != "#vbz") {
                        frappe.dom.freeze('Lade Verarbeitungszentrale...');
                    }
                    window.location.href = navURL;
                } else {
                    window.location.href = navURL;
                }
            }
        }  else {
                if(navURL.endsWith("vbz")) {
                    if (frappe._cur_route != "#vbz") {
                        frappe.dom.freeze('Lade Verarbeitungszentrale...');
                    }
                    window.location.href = navURL;
                } else {
                    window.location.href = navURL;
                }
        }
    } else {
        if(navURL.endsWith("vbz")) {
            if (frappe._cur_route != "#vbz") {
                    frappe.dom.freeze('Lade Verarbeitungszentrale...');
                }
            window.location.href = navURL;
        } else {
            window.location.href = navURL;
        }
    }
});

window.onload = function() {
    window.addEventListener("beforeunload", function (e) {
        if (!!cur_frm) {
            if (['Mitgliedschaft', 'Termin'].includes(cur_frm.doctype)) {
                if (!cur_frm.is_dirty()) {
                    return undefined;
                }

                var confirmationMessage = 'It looks like you have been editing something. '
                                        + 'If you leave before saving, your changes will be lost.';
                
                (e || window.event).returnValue = confirmationMessage; //Gecko + IE
                return confirmationMessage; //Gecko + Webkit, Safari, Chrome etc.
            } else {
                // ***********************************************************************************
                // Handler zum ENTSPERREN von Beratungen
                // Hinweis: Dieser Handler fängt nur das Schliessen des Browsers/Fensters.
                //          Routenwechsel werden unter "check_protect_unprotect_beratung()" verarbeitet
                // ***********************************************************************************
                if(cur_frm.doctype == 'Beratung') {
                    // Handler zum ENTSPERREN von Beratungen
                    frappe.call({
                        method: "mvd.mvd.doctype.beratung.beratung.clear_protection",
                        args:{
                                'beratung': cur_frm.doc.name
                        }
                    });
                    return undefined;
                } else {
                    return undefined;
                }
            }
        }
    });
};

function check_protect_unprotect_beratung() {
    // ***********************************************************************************
    // Handler zum ENTSPERREN von Beratungen
    // Hinweis: Dieser Handler fängt alles ab ausser das Schliessen des Browsers/Fensters.
    //          Dies wird unter "window.onload = function()" verarbeitet
    // ***********************************************************************************
    var beratung_entsperren = false;
    
    // Dieser Abschnitt funktioniert bei Seitenchanges von Beratungsformular nach X, ausgenommen nach "List/Beratung"
    var prev_route_array = frappe.get_prev_route();
    //~ console.log(prev_route_array);
    if (prev_route_array.length > 2) {
        if ((prev_route_array[0] == 'Form')&&(prev_route_array[1] == 'Beratung')) {
            beratung_entsperren = prev_route_array[2];
        }
    }
    
    // Dieser Abschnitt ist die Fallbacklösung für Seitenchanges von Beratungsformular nach "List/Beratung"
    if (!beratung_entsperren) {
        var route_history = frappe.route_history;
        if (route_history.length >= 3) {
            if ((route_history[route_history.length - 3][0] == 'Form')&&(route_history[route_history.length - 3][1] == 'Beratung')) {
                beratung_entsperren = route_history[route_history.length - 3][2];
            }
        }
    }
    
    if (beratung_entsperren) {
        // Entsperren der Beratung
        frappe.call({
            method: "mvd.mvd.doctype.beratung.beratung.clear_protection",
            args:{
                    'beratung': beratung_entsperren
            }
        });
    }
    
    // **********************************
    // Handler zum SPERREN von Beratungen
    // **********************************
    var beratung_sperren = false;
    var cur_route = frappe.get_route();
    if (cur_route.length == 3) {
        if ((cur_route[0] == 'Form')&&(cur_route[1] == 'Beratung')) {
            beratung_sperren = cur_route[2];
        }
    }
    
    if (beratung_sperren) {
        // Entsperren der Beratung
        frappe.call({
            method: "mvd.mvd.doctype.beratung.beratung.set_protection",
            args:{
                    'beratung': beratung_sperren
            }
        });
    }
}
$(document).on("page-change", function() {
    // Sperren/Freigeben von Beratungen
    check_protect_unprotect_beratung();
    
    // Change the timeline specification, from "X days ago" to the exact date and time
    set_timestamps();
    
    // gewährleistung VBZ Beratung Reload
    if (!window.location.hash.includes('#vbz-beratung')&&
        !window.location.hash.includes('#vbz-beratung-alle-se')&&
        !window.location.hash.includes('#vbz_beratung_termine')) {
        if( window.localStorage ) {
            if( localStorage.getItem('firstLoad') ) {
                localStorage.removeItem('firstLoad');
            }
        }
    } else {
        if( window.localStorage ) {
            if( !localStorage.getItem('firstLoad') ) {
                localStorage['firstLoad'] = true;
                window.location.reload();
            } else {
                localStorage.removeItem('firstLoad');
            }
        }
    }
});

// Change the timeline specification, from "X days ago" to the exact date and time
function set_timestamps(){
    if (!window.location.hash.includes('List')) {
        setTimeout(function() {
            // mark navbar
            var timestamps = document.getElementsByClassName("frappe-timestamp");
            for (var i = 0; i < timestamps.length; i++) {
                timestamps[i].innerHTML = timestamps[i].title
            }
        }, 1000);
    }
}

frappe.provide('frappe.mvd.new_mail');
frappe.mvd.new_mail = function(cur_frm, last_email='', kuendigungsmail=false, default_txt=false, default_subject=false, disable_draft=false) {
    var recpts;
    var default_sender;
    var subject = default_subject || __(cur_frm.meta.name) + ': ' + cur_frm.docname;
    var txt_string = '';
    var prefilled_salutation = '';

    if (cur_frm.doctype == 'Beratung') {
        recpts = cur_frm.doc.raised_by || cur_frm.doc.email_id;
        default_sender = frappe.boot.default_beratungs_sender || '';
        if ((!cur_frm.default_terminbestaetigung_email_template)&&(default_txt)) {
            txt_string = default_txt;
        }
    }
    
    if (cur_frm.doctype == 'Mitgliedschaft') {
        recpts = cur_frm.doc.e_mail_1 || '';
        if (!kuendigungsmail) {
            subject = 'Ihre Mitgliedschaft: ' + cur_frm.doc.mitglied_nr;
            prefilled_salutation = cur_frm.doc.briefanrede || '';
            txt_string = '<div>' + prefilled_salutation + '</div>';
        } else {
            subject = kuendigungsmail.subject;
            txt_string = kuendigungsmail.email_body;
        }
        default_sender = 'libracore@mvd.mieterverband.ch'
    }
    
    if (!recpts) {
        recpts = cur_frm.doc.email || cur_frm.doc.email_id || cur_frm.doc.contact_email || cur_frm.doc.e_mail_1
    }
    var temp_email_template = false;
    if (cur_frm.default_rueckfragen_email_template) {
        temp_email_template = cur_frm.default_rueckfragen_email_template;
    }
    if (cur_frm.default_terminbestaetigung_email_template) {
        temp_email_template = cur_frm.default_terminbestaetigung_email_template;
    }
    new frappe.mvd.MailComposer({
        doc: cur_frm.doc,
        frm: cur_frm,
        subject: subject,
        recipients: recpts,
        attach_document_print: false,
        txt: txt_string,
        real_name: cur_frm.doc.real_name || cur_frm.doc.contact_display || cur_frm.doc.contact_name,
        email_template: temp_email_template ? temp_email_template:cur_frm.doc.email_template || '',
        sender: default_sender,
        last_email: last_email ? last_email:'',
        is_a_reply: last_email ? true:false,
        prefilled_salutation: prefilled_salutation,
        disable_draft: disable_draft
    });
}

frappe.provide('frappe.mvd.MailComposer');
frappe.mvd.MailComposer = Class.extend({
    init: function(opts) {
        if (frappe.mvd.active_mail_composer) {
            frappe.mvd.active_mail_composer.dialog.hide();
        }

        $.extend(this, opts);
        this.doc = this.doc || (this.frm && this.frm.doc);

        if (!this.disable_draft && this.doc && this.doc.name && !this.doc.__islocal) {
            this.draft_reference = {
                doctype_reference: this.doc.doctype,
                docname: this.doc.name
            };
            this.draft_key = JSON.stringify([frappe.session.user, this.doc.doctype, this.doc.name]);
        }

        this.load_draft().then(draft => {
            this.draft = draft;
            if (draft && Object.prototype.hasOwnProperty.call(draft.state.fields, 'sender')) {
                this.sender = draft.state.fields.sender;
            }
            return this.make();
        }).catch(() => {
            frappe.msgprint('Der E-Mail-Entwurf konnte nicht geladen werden. Bitte öffnen Sie den E-Mail-Dialog erneut.');
        });
    },

    setup_template_navigator: function() {
        this.dialog.$wrapper.find(".modal-dialog").css("width", "90%");
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", "1200px");
        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: (this.doc && this.doc.sektion_id) || null,
            purpose: ["Text", "email"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                if (selection.selection_type != "textvorlage") {
                    parent_dialog.fields_dict.email_template.set_value(row.email_template || '');
                }
            }
        });
    },
    make: function() {
        var me = this;

        this.dialog = new frappe.ui.Dialog({
            title: (this.title || this.subject || __("New Email")),
            no_submit_on_enter: true,
            fields: this.get_fields(),
            primary_action_label: __("Send"),
            primary_action: function() {
                me.send_action();
            }
        });

        this.delete_draft_btn = $('<button type="button" class="btn btn-default btn-sm"></button>')
            .text(__("Entwurf löschen"))
            .insertBefore(this.dialog.get_primary_btn())
            .on('click', () => this.delete_draft());

        ['recipients', 'cc', 'bcc'].forEach(field => {
            this.dialog.fields_dict[field].get_data = function() {
                const data = me.dialog.fields_dict[field].get_value();
                const txt = data.match(/[^,\s*]*$/)[0] || '';
                let options = [];

                frappe.call({
                    method: "frappe.email.get_contact_list",
                    args: {
                        txt: txt,
                    },
                    callback: (r) => {
                        options = r.message;
                        me.dialog.fields_dict[field].set_data(options);
                    }
                });
                return options;
            }
        });

        this.upload_handler = function(event, attachment) {
            if (me.dialog.display) {
                me.render_attach();
                $(me.dialog.fields_dict.select_attachments.wrapper)
                    .find('[data-file-name]').filter(function() {
                        return $(this).attr('data-file-name') === attachment.name;
                    }).prop('checked', true);
            }
        };
        return this.prepare().then(() => this.restore_draft()).then(() => {
            this.draft_snapshot = JSON.stringify(this.get_draft_state());
            this.setup_draft_events();
            this.setup_template_navigator();
            this.dialog.show();
            frappe.mvd.active_mail_composer = this;
        });
    },

    get_fields: function() {
        let contactList = [];
        var fields= [
            {label:__("To"), fieldtype:"MultiSelect", reqd: 0, fieldname:"recipients",options:contactList},
            {fieldtype: "Section Break"},
            {fieldtype: "Column Break"}, 
            {label:__("CC"), fieldtype:"MultiSelect", fieldname:"cc", options:contactList},
            {fieldtype: "Column Break"}, 
            {label:__("BCC"), fieldtype:"MultiSelect", fieldname:"bcc", options:contactList},
            {fieldtype: "Section Break"},
            {label:__("Email Template"), fieldtype:"Link", options:"Email Template",
                fieldname:"email_template"},
            {fieldtype: "HTML", fieldname: "vorlagenbaum_html"},
            {fieldtype: "Section Break"},
            {label:__("Subject"), fieldtype:"Data", reqd: 1,
                fieldname:"subject", length:524288},
            {fieldtype: "Section Break"},
            {
                label:__("Message"),
                fieldtype:"Text Editor", reqd: 1,
                fieldname:"content"
            },

            {fieldtype: "Section Break"},
            {fieldtype: "Column Break"},
            {label:__("Send me a copy"), fieldtype:"Check",
                fieldname:"send_me_a_copy", 'default': frappe.boot.user.send_me_a_copy},
            {label:__("Send Read Receipt"), fieldtype:"Check",
                fieldname:"send_read_receipt"},
            {label:__("Attach Document Print"), fieldtype:"Check",
                fieldname:"attach_document_print", 'default': 1},
            {label:__("Select Print Format"), fieldtype:"Select",
                fieldname:"select_print_format"},
            {label:__("Select Languages"), fieldtype:"Select",
                fieldname:"language_sel"},
            {fieldtype: "Column Break"},
            {label:__("Select Attachments"), fieldtype:"HTML",
                fieldname:"select_attachments"}
        ];

        // add from if user has access to multiple email accounts
        var email_accounts = frappe.boot.email_accounts.filter(function(account, idx){
            return !in_list(["All Accounts", "Sent", "Spam", "Trash"], account.email_account) &&
                account.enable_outgoing
        })
        if(frappe.boot.email_accounts && email_accounts.length > 1) {
            var sender_options = email_accounts.map(function(e) { return e.email_id; });
            // Vorgegebener Absender (z. B. Mandats-Absender der Sektion) zuoberst, auch wenn er kein eigenes Mailkonto ist;
            // sonst wählte die Auswahl stillschweigend das erste Konto
            if (this.sender && sender_options.indexOf(this.sender) === -1) {
                sender_options = [this.sender].concat(sender_options);
            }
            fields = [
                {label: __("From"), fieldtype: "Select", reqd: 1, fieldname: "sender",
                    options: sender_options }
            ].concat(fields);
        } else {
            if (this.sender) {
                fields = [
                    {label: __("From"), fieldtype: "Select", reqd: 1, fieldname: "sender",
                        options: this.sender }
                ].concat(fields);
            }
        }

        return fields;
    },
    prepare: function() {
        this.setup_subject_and_recipients();
        this.setup_print_language();
        this.setup_print();
        this.setup_attach();
        this.setup_email();
        this.setup_email_template();
        var values = {
            recipients: this.recipients || '',
            cc: this.cc || '',
            bcc: this.bcc || '',
            sender: this.sender || '',
            subject: this.subject || '',
            attach_document_print: this.attach_document_print || 0
        };

        return Promise.all(Object.keys(values).map(key => this.dialog.set_value(key, values[key])))
            .then(() => {
                if (this.draft) return;
                return this.setup_earlier_reply();
            }).then(() => {
                if (!this.draft && this.email_template) {
                    return this.dialog.set_value('email_template', this.email_template);
                }
            });
    },
    setup_subject_and_recipients: function() {
        this.subject = this.subject || "";

        if(!this.forward && !this.recipients && this.last_email) {
            this.recipients = this.last_email.sender;
            this.cc = this.last_email.cc;
            this.bcc = this.last_email.bcc;
        }

        if(!this.forward && !this.recipients) {
            this.recipients = this.frm && this.frm.timeline.get_recipient();
        }

        if(!this.subject && this.frm) {
            // get subject from last communication
            var last = this.frm.timeline.get_last_email();

            if(last) {
                this.subject = last.subject;
                if(!this.recipients) {
                    this.recipients = last.sender;
                }

                // prepend "Re:"
                if(strip(this.subject.toLowerCase().split(":")[0])!="re") {
                    this.subject = __("Re: {0}", [this.subject]);
                }
            }

            if (!this.subject) {
                if (this.frm.subject_field && this.frm.doc[this.frm.subject_field]) {
                    this.subject = __("Re: {0}", [this.frm.doc[this.frm.subject_field]]);
                } else {
                    let title = this.frm.doc.name;
                    if(this.frm.meta.title_field && this.frm.doc[this.frm.meta.title_field]
                        && this.frm.doc[this.frm.meta.title_field] != this.frm.doc.name) {
                        title = `${this.frm.doc[this.frm.meta.title_field]} (#${this.frm.doc.name})`;
                    }
                    this.subject = `${__(this.frm.doctype)}: ${title}`;
                }
            }
        }

        if (this.frm && !this.recipients) {
            this.recipients = this.frm.doc[this.frm.email_field];
        }
    },

    setup_email_template: function() {
        var me = this;

        this.dialog.fields_dict["email_template"].df.onchange = () => {
            if (me.restoring_draft) return;

            var email_template = me.dialog.fields_dict.email_template.get_value();
            if (!email_template) return;

            var prepend_reply = function(reply) {
                if(me.reply_added===email_template) {
                    return;
                }
                var content_field = me.dialog.fields_dict.content;
                var subject_field = me.dialog.fields_dict.subject;
                var content = content_field.get_value() || "";
                var subject = subject_field.get_value() || "";

                // vorbefüllte Anrede wieder entfernen, da die Vorlagen ihre eigene Anrede mitbringt
                if (me.prefilled_salutation) {
                    var salutation = me.prefilled_salutation.trim();
                    var tmp = document.createElement('div');
                    tmp.innerHTML = content;
                    var blocks = tmp.querySelectorAll('p, div');
                    for (var i = 0; i < blocks.length; i++) {
                        if (blocks[i].textContent.trim() === salutation) {
                            blocks[i].remove();
                            break;
                        }
                    }
                    content = tmp.innerHTML;
                }

                var parts = content.split('<!-- salutation-ends -->');

                if(parts.length===2) {
                    content = [reply.message, "<br>", parts[1]];
                } else {
                    content = [reply.message, "<br>", content];
                }

                me.reply_added = email_template;

                return Promise.all([content_field.set_value(content.join('')),
                    subject_field.set_value(reply.subject)]);
            }

            return new Promise((resolve, reject) => frappe.call({
                method: 'frappe.email.doctype.email_template.email_template.get_email_template',
                args: {
                    template_name: email_template,
                    doc: me.doc,
                    _lang: me.dialog.get_value("language_sel")
                },
                callback: function(r) {
                    if (r.exc) return reject(r.exc);
                    Promise.resolve(prepend_reply(r.message)).then(resolve, reject);
                },
                error: reject
            }));
        }
    },

    draft_request: function(method, args) {
        frappe.mvd.mail_draft_requests = frappe.mvd.mail_draft_requests || {};
        var queue = frappe.mvd.mail_draft_requests;
        var pending = queue[this.draft_key] || Promise.resolve();
        var request = pending.catch(() => {}).then(() => new Promise((resolve, reject) => {
            if (frappe.is_online && !frappe.is_online()) return reject(new Error('Offline'));
            frappe.call({
                method: 'mvd.mvd.utils.mail_drafts.' + method,
                args: $.extend({}, this.draft_reference, args),
                callback: r => r.exc ? reject(r.exc) : resolve(r.message),
                error: reject
            });
        }));

        queue[this.draft_key] = request;
        var release = () => {
            if (queue[this.draft_key] === request) delete queue[this.draft_key];
        };

        request.then(release, release);

        return request
    },

    load_draft: function() {
        if (!this.draft_reference) return Promise.resolve(null);
        return this.draft_request('load_draft_mail').then(draft => {
            if (!draft) return null;
            var saved = (draft.state.context || {}).mail_context;
            var current = this.get_draft_context();
            if (saved && saved.action === current.action && saved.communication === current.communication &&
                    (current.action === 'new' || current.communication)) {
                return draft;
            }
            this.replace_draft = true;
            return null;
        });
    },

    get_draft_context: function() {
        var action = this.draft_action || (this.forward ? 'forward' : this.is_a_reply ? 'reply' : 'new');
        var email = action !== 'new' && (this.last_email ||
            (this.frm && this.frm.timeline.get_last_email(true)));
        return {
            action: action,
            communication: (email && email.name) || ''
        };
    },

    get_draft_fieldnames: function() {
        return [
            'sender',
            'recipients',
            'cc',
            'bcc',
            'email_template',
            'subject',
            'content',
            'send_me_a_copy',
            'send_read_receipt',
            'attach_document_print',
            'select_print_format',
            'language_sel'
        ];
    },

    get_attachment_selection: function() {
        var wrapper = $(this.dialog.fields_dict.select_attachments.wrapper);
        return {
            files: wrapper.find('[data-file-name]:checked').map(function() {
                return $(this).attr('data-file-name');
            }).get(),
            pdf: wrapper.find('[data-pdf-file]:checked').map(function() {
                return $(this).attr('data-pdf-file');
            }).get()
        };
    },

    apply_attachment_selection: function(selection) {
        var wrapper = $(this.dialog.fields_dict.select_attachments.wrapper);
        ['data-file-name', 'data-pdf-file'].forEach((attribute, index) => {
            var selected = selection[index ? 'pdf' : 'files'] || [];
            wrapper.find('[' + attribute + ']').each(function() {
                $(this).prop('checked', selected.indexOf($(this).attr(attribute)) !== -1);
            });
        });
    },

    get_draft_state: function() {
        var fields = {};
        this.get_draft_fieldnames().forEach(key => {
            if (this.dialog.fields_dict[key]) {
                var value = this.dialog.get_value(key);
                fields[key] = value == null ? '' : value;
            }
        });
        return {
            version: 1,
            fields: fields,
            selection: this.get_attachment_selection(),
            attachments: this.attachments || [],
            context: {
                mail_context: this.get_draft_context(),
                is_a_reply: this.is_a_reply || false,
                forward: this.forward || false,
                reply_added: this.reply_added || '',
                prefilled_salutation: this.prefilled_salutation || '',
                title: this.dialog.title,
                send_context: this.send_context || '',
                print_letterhead: this.draft_print_letterhead == null ?
                    this.is_print_letterhead_checked() : this.draft_print_letterhead
            }
        };
    },

    restore_draft: function() {
        if (!this.draft) return Promise.resolve();
        var state = this.draft.state;
        this.restoring_draft = true;
        this.attachments = state.attachments || [];
        var context = state.context || {};
        ['is_a_reply', 'forward', 'reply_added', 'prefilled_salutation', 'send_context'].forEach(key => {
            if (Object.prototype.hasOwnProperty.call(context, key)) this[key] = context[key];
        });
        if (context.title) {
            this.dialog.title = context.title;
            this.dialog.set_title(context.title);
        }
        this.draft_print_letterhead = (state.context || {}).print_letterhead;
        return Promise.all(Object.keys(state.fields).map(key => {
            if (this.get_draft_fieldnames().indexOf(key) !== -1) {
                return this.dialog.set_value(key, state.fields[key]);
            }
        })).then(() => {
            this.restoring_draft = false;
            this.lang_code = this.dialog.get_value('language_sel');
            this.render_attach();
            if (state.selection) this.apply_attachment_selection(state.selection);
            $(this.dialog.fields_dict.select_print_format.wrapper)
                .toggle(!!this.dialog.get_value('attach_document_print'));
        });
    },

    setup_draft_events: function() {
        this.dialog.onhide = () => {
            $(document).off('upload_complete', this.upload_handler);
            if (frappe.mvd.active_mail_composer === this) frappe.mvd.active_mail_composer = null;
            if (!this.sending && !this.sent) {
                this.save_as_draft().catch(() => {
                    frappe.msgprint('Der E-Mail-Entwurf konnte nicht gespeichert werden. Der Dialog bleibt für einen erneuten Versuch geöffnet.');
                    this.dialog.show();
                });
            }
        };
        this.dialog.on_page_show = () => {
            $(document).off('upload_complete', this.upload_handler).on('upload_complete', this.upload_handler);
            frappe.mvd.active_mail_composer = this;
        };
    },

    delete_draft: function() {
        if (this.sending || this.sent || this.deleting_draft) return Promise.resolve();
        this.deleting_draft = true;
        this.delete_draft_btn.prop('disabled', true);
        frappe.dom.freeze('Der E-Mail-Entwurf wird gelöscht...');

        var request = this.draft_reference ? this.draft_request('delete_draft_mail') : Promise.resolve();
        return request.then(() => {
            this.draft = null;
            this.replace_draft = false;
            this.reply_added = '';
            return Promise.all([
                this.dialog.set_value('email_template', ''),
                this.dialog.set_value('content', '')
            ]);
        }).then(() => {
            this.draft_snapshot = JSON.stringify(this.get_draft_state());
        }).catch(() => {
            frappe.msgprint('Der E-Mail-Entwurf konnte nicht gelöscht werden. Bitte versuchen Sie es erneut.');
        }).then(() => {
            this.deleting_draft = false;
            this.delete_draft_btn.prop('disabled', false);
            frappe.dom.unfreeze();
        });
    },

    selected_format: function() {
        return this.dialog.fields_dict.select_print_format.input.value || (this.frm && this.frm.meta.default_print_format) || "Standard";
    },

    get_print_format: function(format) {
        if (!format) {
            format = this.selected_format();
        }

        if (locals["Print Format"] && locals["Print Format"][format]) {
            return locals["Print Format"][format];
        } else {
            return {};
        }
    },

    setup_print_language: function() {
        var me = this;
        var doc = this.doc || cur_frm.doc;
        var fields = this.dialog.fields_dict;

        //Load default print language from doctype
        this.lang_code = doc.language

        if (this.get_print_format().default_print_language) {
            var default_print_language_code = this.get_print_format().default_print_language;
            me.lang_code = default_print_language_code;
        } else {
            var default_print_language_code = null;
        }

        //On selection of language retrieve language code
        $(fields.language_sel.input).change(function(){
            me.lang_code = this.value
        })

        // Load all languages in the select field language_sel
        $(fields.language_sel.input)
            .empty()
            .add_options(frappe.get_languages());

        if (default_print_language_code) {
            $(fields.language_sel.input).val(default_print_language_code);
        } else {
            $(fields.language_sel.input).val(doc.language);
        }
    },

    setup_print: function() {
        // print formats
        var fields = this.dialog.fields_dict;

        // toggle print format
        $(fields.attach_document_print.input).click(function() {
            $(fields.select_print_format.wrapper).toggle($(this).prop("checked"));
        });

        // select print format
        $(fields.select_print_format.wrapper).toggle(false);

        if (this.frm) {
            $(fields.select_print_format.input)
                .empty()
                .add_options(this.frm.print_preview.print_formats)
                .val(this.frm.print_preview.print_formats[0]);
        } else {
            $(fields.attach_document_print.wrapper).toggle(false);
        }

    },
    setup_attach: function() {
        var fields = this.dialog.fields_dict;
        var attach = $(fields.select_attachments.wrapper);

        if (!this.attachments) {
            this.attachments = [];
        }

        let args = {
            folder: 'Home/Attachments',
            on_success: attachment => {
                this.attachments.push(attachment);
                this.upload_handler(null, attachment);
            }
        };

        if(this.frm) {
            args = {
                doctype: this.frm.doctype,
                docname: this.frm.docname,
                folder: 'Home/Attachments',
                on_success: attachment => {
                    this.frm.attachments.attachment_uploaded(attachment);
                    this.upload_handler(null, attachment);
                }
            }
        }

        $(`<h6 class='text-muted add-attachment' style='margin-top: 12px; cursor:pointer;'>
                ${__("Select Attachments")} (Versand im original Format)
            </h6>
            <div class='attach-list'></div>
            <p class='add-more-attachments'>
                <a class='text-muted small'>
                    <i class='octicon octicon-plus' style='font-size: 12px'></i>
                    ${__("Add Attachment")}
                </a>
            </p>
            <h6 class='text-muted add-attachment' style='margin-top: 12px; cursor:pointer;'>
                ${__("Select Attachments")} (Versand als PDF)
            </h6>
            <div class='pdf-attach-list'></div>`).appendTo(attach.empty())
        attach
            .find(".add-more-attachments a")
            .on('click',() => new frappe.ui.FileUploader(args));
        this.render_attach();
    },
    render_attach:function(){
        var selection = this.attachments_rendered ? this.get_attachment_selection() : null;
        var fields = this.dialog.fields_dict;
        var attach = $(fields.select_attachments.wrapper).find(".attach-list").empty();
        var pdf_attach = $(fields.select_attachments.wrapper).find(".pdf-attach-list").empty();

        var files = [];
        if (this.attachments && this.attachments.length) {
            files = files.concat(this.attachments);
        }
        if (this.frm) {
            files = files.concat(this.frm.get_files());
        }

        if(files.length) {
            $.each(files, function(i, f) {
                if (!f.file_name) return;
                f.file_url = frappe.urllib.get_full_url(f.file_url);
                $(repl(`
                    <p class="checkbox">
                        <label>
                            <span><input type="checkbox" data-file-name="${f.name}"></input></span>
                            <span class="small">${f.file_name}</span>
                            <a href="${f.file_url}" target="_blank" class="text-muted small">
                                <i class="fa fa-share" style="vertical-align: middle; margin-left: 3px;"></i>
                            </a>
                        </label>
                    </p>
                `)).appendTo(attach)
                
                if ((f.file_name.includes(".odt")||f.file_name.includes(".docx"))&&f.file_url.includes("http")) {
                    $(repl(`
                        <p class="checkbox">
                            <label>
                                <span><input type="checkbox" data-pdf-file="${f.name}"></input></span>
                                <span class="small">${f.file_name}</span>
                                <a href="${f.file_url}" target="_blank" class="text-muted small">
                                    <i class="fa fa-share" style="vertical-align: middle; margin-left: 3px;"></i>
                                </a>
                            </label>
                        </p>
                    `)).appendTo(pdf_attach)
                }
            });
        }
        if (selection) {
            this.apply_attachment_selection(selection);
        } else {
            this.select_attachments();
        }
        this.attachments_rendered = true;
    },
    select_attachments:function(){
        let me = this;
        if(me.dialog.display) {
            let wrapper = $(me.dialog.fields_dict.select_attachments.wrapper);

            let unchecked_items = wrapper.find('[data-file-name]:not(:checked)').map(function() {
                return $(this).attr("data-file-name");
            });

            $.each(unchecked_items, function(i, filename) {
                wrapper.find('[data-file-name="'+ filename +'"]').prop("checked", true);
            });
        }
    },
    setup_email: function() {
        // email
        var me = this;
        var fields = this.dialog.fields_dict;

        if(this.attach_document_print) {
            $(fields.attach_document_print.input).click();
            $(fields.select_print_format.wrapper).toggle(true);
        }

        $(fields.send_me_a_copy.input).on('click', () => {
            // update send me a copy (make it sticky)
            let val = fields.send_me_a_copy.get_value();
            frappe.db.set_value('User', frappe.session.user, 'send_me_a_copy', val);
            frappe.boot.user.send_me_a_copy = val;
        });

    },

    send_action: function() {
        if (this.sending || this.sent || this.deleting_draft) return;
        var form_values = this.get_values();
        if (!form_values) return;
        if (!form_values.recipients) {
            frappe.msgprint(__("Enter Email Recipient(s)"));
            return;
        }
        var me = this;
        var btn = this.dialog.get_primary_btn();
        var selection = this.get_attachment_selection();
        this.sending = true;
        this.dialog.hide();
        // Bei einem Versandfehler bleibt der aktuelle Draft erhalten
        this.save_as_draft(true).then(() => {
            var send = () => me.send_email(btn, form_values, selection.files, null,
                form_values.attach_document_print ? form_values.select_print_format || '' : null);
            if (!selection.pdf.length) return send();
            frappe.dom.freeze('Bitte warten, die PDF werden erstellt und das E-Mail versendet...');
            return new Promise((resolve, reject) => frappe.call({
                method: 'mvd.mvd.utils.nextcloud.convert_nextcloud_files_to_pdf',
                args: {
                    files: selection.pdf,
                    sektion: me.doc.sektion_id,
                    dt: me.doc.doctype,
                    dn: me.doc.name
                },
                callback: function(r) {
                    frappe.dom.unfreeze();
                    if (r.exc || !r.message || r.message.length !== selection.pdf.length || r.message.some(file => !file)) {
                        return reject(new Error('Die PDF-Anhänge konnten nicht vollständig erstellt werden.'));
                    }
                    selection.files = selection.files.concat(r.message);
                    resolve(send());
                },
                error: function(error) {
                    frappe.dom.unfreeze();
                    reject(error);
                }
            }));
        }).catch(() => {
            me.sending = false;
            me.dialog.show();
            frappe.msgprint('Das E-Mail konnte nicht versendet werden. Ihr Entwurf bleibt im Dialog erhalten. Bitte versuchen Sie es erneut.');
        });
    },

    get_values: function() {
        var form_values = this.dialog.get_values();
        if (!form_values) return null;

        // cc
        for ( var i=0, l=this.dialog.fields.length; i < l; i++ ) {
            var df = this.dialog.fields[i];

            if ( df.is_cc_checkbox ) {
                // concat in cc
                if ( form_values[df.fieldname] ) {
                    form_values.cc = ( form_values.cc ? (form_values.cc + ", ") : "" ) + df.fieldname;
                    form_values.bcc = ( form_values.bcc ? (form_values.bcc + ", ") : "" ) + df.fieldname;
                }

                delete form_values[df.fieldname];
            }
        }

        return form_values;
    },

    save_as_draft: function(force) {
        if (!this.draft_reference || this.sent || this.deleting_draft) return Promise.resolve();
        var snapshot = JSON.stringify(this.get_draft_state());
        if (!force && !this.replace_draft && snapshot === this.draft_snapshot) return Promise.resolve(this.draft);
        return this.draft_request('save_draft_mail', {mail: snapshot}).then(draft => {
            this.draft = draft;
            this.draft_snapshot = snapshot;
            this.replace_draft = false;
            return draft;
        });
    },

    send_email: function(btn, form_values, selected_attachments, print_html, print_format) {
        var me = this;
        if(!form_values.recipients) {
            frappe.msgprint(__("Enter Email Recipient(s)"));
            return;
        }

        if(!form_values.attach_document_print) {
            print_html = null;
            print_format = null;
        }


        if(me.frm && !frappe.model.can_email(me.doc.doctype, me.frm)) {
            me.sending = false;
            me.dialog.show();
            frappe.msgprint(__("You are not allowed to send emails related to this document"));
            return;
        }

        return frappe.call({
            method:"mvd.mvd.utils.mail_drafts.send_mail",
            args: {
                draft_modified: me.draft && me.draft.modified,
                recipients: form_values.recipients,
                cc: form_values.cc,
                bcc: form_values.bcc,
                subject: form_values.subject,
                content: form_values.content,
                doctype: me.doc.doctype,
                name: me.doc.name,
                send_context: me.send_context || '',
                print_html: print_html,
                send_me_a_copy: form_values.send_me_a_copy,
                print_format: print_format,
                sender: form_values.sender||me.sender,
                sender_full_name: form_values.sender?frappe.user.full_name():undefined,
                email_template: form_values.email_template,
                attachments: selected_attachments,
                _lang : me.lang_code,
                read_receipt:form_values.send_read_receipt,
                print_letterhead: me.draft_print_letterhead == null ?
                    me.is_print_letterhead_checked() : me.draft_print_letterhead,
            },
            btn: btn,
            callback: function(r) {
                if(!r.exc) {
                    me.sending = false;
                    me.sent = !r.message["emails_not_sent_to"];
                    if (me.sent) me.dialog.hide();
                    frappe.utils.play_sound("email");
                    if(r.message["emails_not_sent_to"]) {
                        frappe.msgprint(__("Email not sent to {0} (unsubscribed / disabled)",
                            [ frappe.utils.escape_html(r.message["emails_not_sent_to"]) ]) );
                    }

                    if (me.frm) {
                        if (me.frm.doctype == 'Beratung') {
                            locals.rueckfrage_erzeugt = true;
                        }
                        // clear input
                        me.frm.timeline.input && me.frm.timeline.input.val("");
                        me.frm.reload_doc();
                    }

                    // try the success callback if it exists
                    if (me.sent && me.success) {
                        try {
                            me.success(r);
                        } catch (e) {
                            console.log(e);
                        }
                    }

                } else {
                    me.sending = false;
                    me.dialog.show();
                    frappe.msgprint(__("There were errors while sending email. Please try again."));

                    // try the error callback if it exists
                    if (me.error) {
                        try {
                            me.error(r);
                        } catch (e) {
                            console.log(e);
                        }
                    }
                }
            },
            error: function() {
                me.sending = false;
                me.dialog.show();
            }
        });
    },

    is_print_letterhead_checked: function() {
        if (this.frm && $(this.frm.wrapper).find('.form-print-wrapper').is(':visible')){
            return $(this.frm.wrapper).find('.print-letterhead').prop('checked') ? 1 : 0;
        } else {
            return (frappe.model.get_doc(":Print Settings", "Print Settings") ||
                { with_letterhead: 1 }).with_letterhead ? 1 : 0;
        }
    },

    setup_earlier_reply: function() {
        let fields = this.dialog.fields_dict;
        let signature = frappe.boot.user.email_signature || "";

        if(!frappe.utils.is_html(signature)) {
            signature = signature.replace(/\n/g, "<br>");
        }

        if(this.txt) {
            this.message = this.txt + (this.message ? ("<br><br>" + this.message) : "");
        }

        if(this.real_name) {
            this.message = '<p>'+__('Dear') +' '
                + this.real_name + ",</p><!-- salutation-ends --><br>" + (this.message || "");
        }

        if(this.message && signature && this.message.includes(signature)) {
            signature = "";
        }

        let reply = (this.message || "") + (signature ? ("<br>" + signature) : "");
        let content = '';

        if (this.is_a_reply === 'undefined') {
            this.is_a_reply = true;
        }

        if (this.is_a_reply) {
            let last_email = this.last_email;

            if (!last_email) {
                last_email = this.frm && this.frm.timeline.get_last_email(true);
            }

            if (!last_email) return;

            let last_email_content = last_email.original_comment || last_email.content;

            // convert the email context to text as we are enclosing
            // this inside <blockquote>
            last_email_content = this.html2text(last_email_content).replace(/\n/g, '<br>');

            // clip last email for a maximum of 20k characters
            // to prevent the email content from getting too large
            if (last_email_content.length > 20 * 1024) {
                last_email_content += '<div>' + __('Message clipped') + '</div>' + last_email_content;
                last_email_content = last_email_content.slice(0, 20 * 1024);
            }

            let communication_date = last_email.communication_date || last_email.creation;
            content = `
                <div><br></div>
                ${reply}
                ${frappe.separator_element}
                <p>${__("On {0}, {1} wrote:", [frappe.datetime.global_date_format(communication_date) , last_email.sender])}</p>
                <blockquote>
                ${last_email_content}
                </blockquote>
            `;
        } else {
            content = "<div><br></div>" + reply;
        }
        return fields.content.set_value(content);
    },

    html2text: function(html) {
        // convert HTML to text and try and preserve whitespace
        var d = document.createElement( 'div' );
        d.innerHTML = html.replace(/<\/div>/g, '<br></div>')  // replace end of blocks
            .replace(/<\/p>/g, '<br></p>') // replace end of paragraphs
            .replace(/<br>/g, '\n');
        let text = d.textContent;

        // replace multiple empty lines with just one
        return text.replace(/\n{3,}/g, '\n\n');
    }
});

// Funktion zum Formattieren von Telefonnummern
frappe.provide('frappe.mvd.apply_phone_format');
frappe.mvd.apply_phone_format = function(control) {
    if (!control || !control.$input) return;

    control.$input.off('input').on('input', function(e) {
        let cursor_pos = this.selectionStart;
        let val = this.value;
        if (!val) return;

        // 1. Ziffern extrahieren (alles außer Zahlen weg)
        // Das ist unsere Basis, egal was der User eingibt (+, 00, spaces)
        let digits = val.replace(/[^\d]/g, '');

        let is_intl = false;
        let clean_digits = digits; // Ziffern OHNE Präfix (also ohne 00)

        // 2. Erkennung: Ist es international?
        if (val.trim().indexOf('+') === 0) {
            is_intl = true;
            // digits ist schon rein (z.B. 4179...)
        } else if (digits.indexOf('00') === 0) {
            is_intl = true;
            clean_digits = digits.substring(2); // Die 00 vorne abschneiden
        } else if (digits.indexOf('41') === 0 && val.trim().indexOf('0') !== 0) {
            // Spezialfall: Fängt mit 41 an, aber User hat keine 0 getippt
            is_intl = true;
            // digits ist schon rein
        }

        let formatted = "";

        // 3. Formatierung anwenden
        if (is_intl) {
            // A) SCHWEIZ International (0041...) -> Mit Leerzeichen gruppieren
            if (clean_digits.indexOf('41') === 0 && clean_digits.length <= 11) {
                formatted = "00" + clean_digits.substring(0, 2); // 0041
                if (clean_digits.length > 2) formatted += " " + clean_digits.substring(2, 4); // 79
                if (clean_digits.length > 4) formatted += " " + clean_digits.substring(4, 7); // 123
                if (clean_digits.length > 7) formatted += " " + clean_digits.substring(7, 9); // 45
                if (clean_digits.length > 9) formatted += " " + clean_digits.substring(9, 11); // 67
                // Falls länger als 11 Stellen (Extension?), einfach anhängen
                if (clean_digits.length > 11) formatted += clean_digits.substring(11);
            } 
            // B) ANDERES LAND International -> Einfach 00 + Ziffern (keine Gruppierung)
            else {
                formatted = "00" + clean_digits;
            }
        } else {
            // C) NATIONAL (079...) -> Standard Gruppierung
            if (digits.length > 0) {
                formatted = digits.substring(0, 3);
                if (digits.length > 3) formatted += " " + digits.substring(3, 6);
                if (digits.length > 6) formatted += " " + digits.substring(6, 8);
                if (digits.length > 8) formatted += " " + digits.substring(8, 10);
                if (digits.length > 10) formatted += digits.substring(10);
            }
        }

        // 4. Wert setzen und Cursor korrigieren
        if (formatted !== this.value) {
            let old_val_length = val.length;
            this.value = formatted;

            // Modell-Update
            if (control.doc && control.df && control.df.fieldname) {
                 control.doc[control.df.fieldname] = formatted;
            }

            // NEUE CURSOR-LOGIK
            let new_cursor_pos = 0;
            let digits_before = val.substring(0, cursor_pos).replace(/[^\d]/g, '');
            
            // Spezialfall: Wenn wir von "nichts" oder "41" auf "0041" springen
            // erhöhen wir den Zähler für die bereits "verarbeiteten" Ziffern
            let formatted_digits = formatted.replace(/[^\d]/g, '');
            let digits_added_at_start = 0;

            // Wenn der User 41 tippt und wir 0041 daraus machen, 
            // hat das System 2 Ziffern (00) vorne hinzugefügt.
            if (is_intl && digits_before.indexOf('00') !== 0 && formatted.indexOf('00') === 0) {
                digits_added_at_start = 2;
            }

            let counted_digits = 0;
            let target_digits = digits_before.length + digits_added_at_start;

            for (let i = 0; i < formatted.length; i++) {
                if (counted_digits >= target_digits) break;
                if (/\d/.test(formatted[i])) {
                    counted_digits++;
                }
                new_cursor_pos = i + 1;
            }

            // Verhindern, dass der Cursor vor dem 00 landet
            if (is_intl && new_cursor_pos < 2) new_cursor_pos = 2;

            this.setSelectionRange(new_cursor_pos, new_cursor_pos);
        }
    });
};

// Gemeinsame Funktion für Beratungs-Termin Erstellung
// Kann sowohl von Mitgliedschaft als auch von Kunden aufgerufen werden
// Als globale Funktion definiert, damit sie von Mitgliedschaft und Kunden DocTypes genutzt werden kann
frappe.provide('frappe.mvd.termin_quick_entry');
frappe.mvd.termin_quick_entry = function(config) {
    /*
    config = {
        sektion_id: string,
        telefon: string,
        typ_default: string,
        beratung_source: string,  // Name der Beratung (nur wenn direkte Terminerstellung aus Beratung)
        beratung_filter: object,  // z.B. {'mv_mitgliedschaft': 'MV...'} oder {'faktura_kunde': 'K-...'}
        create_kwargs: object     // z.B. {'mitgliedschaft': 'MV...'} oder {'faktura_kunde': 'K-...', 'mitgliedschaft': '...'}
    }
    */
    frappe.call({
        'method': "mvd.mvd.doctype.beratung.beratung.get_beratungsorte",
        'args': {
            'sektion': config.sektion_id
        },
        'callback': function(r) {
            var orte = " \n" + r.message.ort_string;
            var default_von = frappe.datetime.nowdate();
            frappe.call({
                method: "mvd.mvd.doctype.arbeitsplan_beratung.arbeitsplan_beratung.zeige_verfuegbarkeiten",
                args:{
                    'sektion': config.sektion_id,
                    'datum': frappe.datetime.nowdate(),
                    'marked': ''
                },
                callback: function(verfuegbarkeiten) {
                    var verfuegbarkeiten_html = '<p>Leider sind <b>keine</b> Berater*in verfügbar</p>';
                    if (verfuegbarkeiten.message) {
                        verfuegbarkeiten_html = verfuegbarkeiten.message;
                    }
                    var tel = config.telefon || '';
                    var defaultArt = config.sektion_id == 'MVBE' ? 'telefonisch' : 'persönlich';
                    var d = new frappe.ui.Dialog({
                        'title': __('Termin erstellen'),
                        'selected_termine': [],
                        'fields': [
                            {'fieldname': 'beratung', 'fieldtype': 'Link', 'label': __('Für Beratung'), 'options': 'Beratung', 'reqd': 0, 'hidden': !config.beratung_source ? 1:0, 'default': config.beratung_source ? config.beratung_source:'', 'read_only': config.beratung_source ? 1:0,
                                'get_query': function() {
                                    return {
                                        filters: config.beratung_filter
                                    }
                                }
                            },
                            {'fieldname': 'neue_beratung', 'fieldtype': 'Check', 'label': __('Erstelle neue Beratung'), 'default': !config.beratung_source ? 1:0, 'hidden': config.beratung_source ? 1:0,
                                'change': function() {
                                    if (d.get_value('neue_beratung') == 1) {
                                        d.set_df_property('beratung', 'reqd', 0);
                                        d.set_df_property('beratung', 'hidden', 1);
                                    } else {
                                        d.set_df_property('beratung', 'reqd', 1);
                                        d.set_df_property('beratung', 'hidden', 0);
                                    }
                                }
                            },
                            {'fieldname': 'ort', 'fieldtype': 'Select', 'label': __('Ort'), 'options': orte, 'reqd': 1, 'default': '',
                                'change': function() {
                                    // Setzen der Termin-Art auf Basis des Defaults gem. gewähltem Ort
                                    if (d.get_value('ort')) {
                                        frappe.db.get_value("Beratungsort", d.get_value('ort'), "default_art", (r) => {
                                            if (r.default_art) {
                                                d.set_value("art", r.default_art);
                                            }
                                        });
                                    }
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'art', 'fieldtype': 'Select', 'label': __('Art'), 'options': 'telefonisch\npersönlich', 'reqd': 1, 'default': defaultArt, 
                                'change': function() {
                                    if (d.get_value('art') == 'telefonisch') {
                                        d.set_df_property('telefonnummer', 'reqd', 1);
                                    } else {
                                        d.set_df_property('telefonnummer', 'reqd', 0);
                                    }
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'fachskills', 'fieldtype': 'Table MultiSelect', 'label': __('Fachskills'), 'options': 'Termin Kontaktperson Multi Fachskill', 'reqd': 0,
                                'change': function() {
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'sprache', 'fieldtype': 'Link', 'label': __('Sprache'), 'options': 'Language', 'reqd': 0,
                                'change': function() {
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'typ', 'fieldtype': 'Select', 'label': __('Beratungstyp'), 'default': config.typ_default, 'options': 'Unspezifisch\nPrivat\nGeschäft', 'reqd': 1, 'hidden': config.sektion_id == 'MVZH' ? 0:1,
                                'change': function() {
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'telefonnummer', 'fieldtype': 'Data', 'label': __('Telefonnummer'), 'default': tel, 'reqd': 1},
                            {'fieldname': 'von', 'fieldtype': 'Date', 'label': __('Datum'), 'reqd': 1, 'default': default_von, 'description': '"Datum" ist relevant für die Anzeige der Verfügbarkeiten. Es wird immer in dessen Zukunft geblickt.',
                                'change': function() {
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'show_reserved_only', 'fieldtype': 'Check', 'label': __('Zeige nur reservierte'), 'default': 0,
                                'change': function() {
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'short_results', 'fieldtype': 'Check', 'label': __('Zeige 14 Tage'), 'default': 1,
                                'change': function() {
                                    // aktualisierung verfügbarkeiten
                                    aktualisiere_verfuegbarkeiten(config, d);
                                }
                            },
                            {'fieldname': 'wunsch_berater_in', 'fieldtype': 'Link', 'label': __('Wunsch-Berater*in'), 'options': 'Termin Kontaktperson', 'reqd': 0,
                                'get_query': function() {
                                    return {
                                        filters: {
                                            'sektion_id': config.sektion_id
                                        }
                                    }
                                }
                            },
                            {'fieldname': 'kontaktperson', 'fieldtype': 'Link', 'label': __('Berater*in'), 'options': 'Termin Kontaktperson', 'reqd': 1,
                                'get_query': function() {
                                    return {
                                        filters: {
                                            'sektion_id': config.sektion_id
                                        }
                                    }
                                },
                                'change': function() {
                                    if (d.get_value('kontaktperson') && d.selected_termine.length < 1) { // darf nicht ausgeführt werden wenn ein Termin gewählt wird, siehe #1902
                                        var kontaktperson = d.get_value('kontaktperson');
                                        frappe.call({
                                            method: "mvd.mvd.doctype.beratung.beratung.get_beratungsorte",
                                            args:{
                                                'sektion': config.sektion_id,
                                                'kontakt': kontaktperson
                                            },
                                            callback: function(r) {
                                                if (d.selected_termine.length > 0 || d.get_value('kontaktperson') != kontaktperson) {
                                                    return;
                                                }
                                                if (r.message) {
                                                    // hinterlegen von Orten auf Basis Kontakt
                                                    var orte_kontaktbasis = " \n" + r.message.ort_string;
                                                    if ((d.get_value('ort'))&&(d.get_value('ort') != ' ')&&(!orte_kontaktbasis.includes(d.get_value('ort')))) {
                                                        d.set_value('ort', '');
                                                    }
                                                    d.set_df_property('ort', 'options', orte_kontaktbasis);
                                                } else {
                                                    // Keine Orte zu Kontakt
                                                    d.set_value('ort', '');
                                                    d.set_df_property('ort', 'options', '');
                                                }

                                                // aktualisierung verfügbarkeiten
                                                aktualisiere_verfuegbarkeiten(config, d);
                                            }
                                        });
                                    } else {
                                        // reset to default
                                        d.set_df_property('ort', 'options', orte);
                                        // aktualisierung verfügbarkeiten
                                        aktualisiere_verfuegbarkeiten(config, d);
                                    }
                                }
                            },
                            {'fieldname': 'notiz', 'fieldtype': 'Text Editor', 'label': __('Notiz (Intern)')},
                            {'fieldname': 'verfuegbarkeiten_titel', 'fieldtype': 'HTML', 'options': '<h4>Berater*innen Verfügbarkeiten</h4>'},
                            {'fieldname': 'verfuegbarkeiten_html', 'fieldtype': 'HTML', 'label': '', 'options': verfuegbarkeiten_html}
                        ],
                        'primary_action': function(values) {
                            if (d.termin_wird_erstellt) {
                                return;
                            }
                            if (d.selected_termine.length < 1) {
                                frappe.msgprint("Bitte wählen Sie mindestens einen Termin aus.");
                                return;
                            }
                            
                            d.termin_wird_erstellt = true;
                            d.get_primary_btn().prop('disabled', true);
                            var buchung_gestartet = false;
                            var buchung_erfolgreich = false;
                            var erstellen_freigeben = function() {
                                d.termin_wird_erstellt = false;
                                d.get_primary_btn().prop('disabled', false);
                            };
                            // Die beim Auswählen angezeigte Person für den Abgleich festhalten
                            var berater_in = d.selected_beratungsperson;
                            frappe.call({
                                method: "mvd.mvd.doctype.beratung.beratung.get_termin_block_data",
                                args:{
                                    'abp_zuweisungen': d.selected_termine.join('-')
                                },
                                callback: function(r) {
                                    if (r.message && r.message.length > 0) {
                                        var termin_block_data = r.message;
                                        if (termin_block_data.some(function(termin) {
                                            return termin.beratungsperson != berater_in;
                                        })) {
                                            frappe.msgprint("Die Berater*in des gewählten Termins wurde in der Zwischenzeit im Arbeitsplan geändert. Bitte wählen Sie die Termine erneut aus.");
                                            return;
                                        }

                                        var kwargs = Object.assign({
                                            'termin_block_data': termin_block_data,
                                            'art': values.art,
                                            'ort': values.ort,
                                            'berater_in': berater_in,
                                            'telefonnummer': values.telefonnummer,
                                            'notiz': values.notiz,
                                            'wunsch_berater_in': values.wunsch_berater_in,
                                            'fachskill': values.fachskills||'',
                                            'sprache': values.sprache||'',
                                        }, config.create_kwargs);

                                        if (values.neue_beratung != 1) {
                                            kwargs['beratung'] = values.beratung;
                                        }

                                        buchung_gestartet = true;
                                        frappe.call({
                                            method: "mvd.mvd.doctype.beratung.beratung.create_neue_beratung",
                                            args: kwargs,
                                            freeze: true,
                                            freeze_message: values.neue_beratung == 1 ? 'Erstelle Beratung und Termin...':'Erstelle Termin...',
                                            callback: function(r)
                                            {
                                                if (r.message) {
                                                    buchung_erfolgreich = true;
                                                    d.hide();
                                                    // Maildaten nur in diesem Tab und für die gebuchte Beratung übergeben.
                                                    sessionStorage.setItem("mvd_termin_mail:" + r.message, JSON.stringify({
                                                        termin_block_data: termin_block_data,
                                                        art: kwargs.art,
                                                        ort: kwargs.ort,
                                                        telefonnummer: kwargs.telefonnummer || '',
                                                        berater_in: berater_in
                                                    }));
                                                    
                                                    if (cur_frm && cur_frm.doc.name == r.message) {
                                                        cur_frm.reload_doc();
                                                    } else {
                                                        frappe.set_route("Form", "Beratung", r.message);
                                                    }
                                                }
                                            },
                                            always: function() {
                                                if (!buchung_erfolgreich) {
                                                    erstellen_freigeben();
                                                }
                                            }
                                        });
                                    } else {
                                        frappe.msgprint("Ups, da ist etwas schief gelaufen.");
                                    }
                                },
                                always: function() {
                                    if (!buchung_gestartet) {
                                        erstellen_freigeben();
                                    }
                                }
                            });
                        },
                        'primary_action_label': __('Erstellen'),
                        'checkbox_clicked': function(cb) {
                            var termin = $(cb).attr('data-abpzuweisung');
                            var ort = $(cb).attr('data-ort');
                            var beratungsperson = $(cb).attr('data-beratungsperson');
                            var index = d.selected_termine.indexOf(termin);
                            // Den sichtbaren Checkbox-Zustand übernehmen, nicht die interne Auswahl umkehren
                            if (!cb.checked) {
                                if (index > -1) {
                                    d.selected_termine.splice(index, 1);
                                }
                                if (d.selected_termine.length < 1) {
                                    // letzter Termin abgewählt: Berater*in und Ort wieder freigeben (#2168)
                                    d.selected_beratungsperson = null;
                                    d.set_value('kontaktperson', '');
                                    d.set_value('ort', '');
                                }
                            } else if (index < 0) {
                                if (d.selected_termine.length > 0 && d.selected_beratungsperson != beratungsperson) {
                                    // weitere Termine nur bei derselben Berater*in (#2168)
                                    cb.checked = false;
                                    frappe.msgprint("Dieser Termin gehört zu einer anderen Berater*in als der bereits gewählte Termin.");
                                    return;
                                }
                                var erster_termin = d.selected_termine.length < 1;
                                // Auswahl vor den Feldänderungen setzen, damit deren Abfragen den aktuellen Stand verwenden
                                d.selected_termine.push(termin);
                                d.selected_beratungsperson = beratungsperson;
                                // Berater*in und Ort immer vom gewählten Termin übernehmen (#2168)
                                if (d.get_value('kontaktperson') != beratungsperson) {
                                    d.set_value('kontaktperson', beratungsperson)
                                }
                                if (erster_termin && d.get_value('ort') != ort) {
                                    d.set_df_property('ort', 'options', orte);
                                    d.set_value('ort', ort)
                                }
                            }
                            if (d.selected_termine.length > 0) {
                                d.set_df_property("ort", "read_only", 1);
                                d.set_df_property("kontaktperson", "read_only", 1);
                            } else {
                                d.set_df_property("ort", "read_only", 0);
                                d.set_df_property("kontaktperson", "read_only", 0);
                            }
                            
                        }
                    });
                    d.show();
                }
            });
        }
    });
};
// Hilfsfunktion für: frappe.mvd.termin_quick_entry
function aktualisiere_verfuegbarkeiten(config, dialog) {
    // nur die Antwort der jüngsten Abfrage anzeigen, überholte verwerfen (#2168)
    dialog.verfuegbarkeiten_abfrage = (dialog.verfuegbarkeiten_abfrage || 0) + 1;
    var abfrage = dialog.verfuegbarkeiten_abfrage;
    frappe.call({
        method: "mvd.mvd.doctype.arbeitsplan_beratung.arbeitsplan_beratung.zeige_verfuegbarkeiten",
        args:{
            'sektion': config.sektion_id,
            'datum': dialog.get_value('von'),
            'beraterin': dialog.get_value('kontaktperson')||'',
            'ort': dialog.get_value('ort')||'',
            'marked': dialog.selected_termine.join('-'),
            'short_results': dialog.get_value('short_results'),
            'art': dialog.get_value('art')||'',
            'fachskill': dialog.get_value('fachskills')||'',
            'sprache': dialog.get_value('sprache')||'',
            'show_reserved_only': dialog.get_value('show_reserved_only'),
            'beratungstyp': dialog.get_value('typ')
        },
        callback: function(r) {
            if (abfrage != dialog.verfuegbarkeiten_abfrage) {
                return;
            }
            if (r.message) {
                // anzeigen der Verfügbarkeiten
                dialog.set_df_property('verfuegbarkeiten_html', 'options', r.message);
                // Während der Abfrage kann sich die Auswahl ändern, ohne eine neue Abfrage auszulösen.
                // Deshalb die Häkchen immer aus der aktuellen Dialogauswahl übernehmen.
                dialog.fields_dict.verfuegbarkeiten_html.$wrapper.find('input[data-abpzuweisung]').each(function() {
                    this.checked = dialog.selected_termine.indexOf($(this).attr('data-abpzuweisung')) > -1;
                });
            } else {
                // keine freien Beratungspersonen
                dialog.set_df_property('verfuegbarkeiten_html', 'options', '<p>Leider sind <b>keine</b> Berater*in verfügbar</p>');
            }
        }
    });
}

// Eventlistener für den Schlichtungsbehörden Knopf
frappe.provide('frappe.mvd');
frappe.mvd.schlichtungsbehoerde_listener = function(frm, field_name) {
    if (!frm || !frm.fields_dict[field_name]) return;

    $(frm.fields_dict[field_name].wrapper)
        .off('click', '.btn-schlichtung')
        .on('click', '.btn-schlichtung', function(e) {
            e.preventDefault();
            
            var doc_name = $(this).attr('data-name');
            var doc_type = $(this).attr('data-type');
            
            if (!doc_name) {
                frappe.msgprint(__('Fehler: Keine Mitgliedschafts-ID gefunden.'));
                return;
            }
            
            frappe.show_alert({
                message: __('Prüfe Adresse und suche Behörde...'), 
                indicator: 'blue'
            });

            frappe.call({
                method: 'mvd.mvd.doctype.mitgliedschaft.mitgliedschaft.get_arbitration_authority_with_validation',
                args: {
                    doc_id: doc_name,
                    doc_type: doc_type
                },
                callback: function(r) {
                    if (r.message && r.message.success) {
                        frappe.show_alert({message: __('Behörde gefunden!'), indicator: 'green'});
                        
                        var raw_address = r.message.aa_address_html;
                        var formatted_address = raw_address.replace(/,\s*/g, '<br>');
                        
                        frappe.msgprint({
                            title: __('Zuständige Schlichtungsbehörde'),
                            message: formatted_address,
                            indicator: 'blue'
                        });
                        
                        if (frm && typeof frm.reload_doc === 'function') {
                            frm.reload_doc();   
                        }
                    } else {
                        frappe.msgprint({
                            title: __('Hinweis'),
                            indicator: 'orange',
                            message: r.message ? r.message.message : __('Ein unerwarteter Fehler ist aufgetreten.')
                        });
                    }
                }
            });
        });
};

frappe.provide("mvd_dialoge");
mvd_dialoge.erstelle_mitgliedschafts_rechnung = class ErstelleMitgliedschaftsRechnung {
    constructor(opts) {
        this.settings = opts.settings;
        this.druckvorlagen = opts.druckvorlagen;
        this.folgejahr = opts.folgejahr || false;
        this.jahr = opts.jahr || 0;
        this.dialog =  new frappe.ui.Dialog({
            title: "Rechnungs Erstellung",
            no_submit_on_enter: true,
            fields: [frappe.mvd.rechnungs_bankkonto_feld()].concat(this.get_fields()),
            primary_action_label: "Erstellen",
            primary_action: () => {
                this.dialog.hide();
                this.call_primary_action();
            }
        });

        
        this.dialog.$wrapper.find(".modal-dialog").css("width", `${opts.modal_width || '50'}%`);
        this.dialog.$wrapper.find(".modal-dialog").css("min-width", `${opts.modal_min_width || '700'}px`);
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", `${opts.modal_max_width || '1200'}px`);

        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: cur_frm.doc.sektion_id || null, // null zeigt alle an
            purpose: ["Text", "druck"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                parent_dialog.fields_dict.druckvorlage.set_value(row.druckvorlage || '');
            }
        });

        frappe.mvd.initialisiere_rechnungs_bankkonto(this.dialog, cur_frm.doc.sektion_id);
        this.dialog.show();
    }

    get_fields() {
        var me = this;
        let druckvorlagen = me.druckvorlagen;
        return [
            {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 1, 'options': 'Druckvorlage', 'read_only': 0,
                'get_query': function() {
                    return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                }
            },
            {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"},
            {'fieldname': 'bar_bezahlt', 'fieldtype': 'Check', 'label': 'Zahlung vor Ort', 'reqd': 0, 'default': 0, 'hidden': cur_frm.doc.status_c != 'Online-Anmeldung' ? 0:1,
                'change': function() {
                    if (me.dialog.get_value('bar_bezahlt') == 1) {
                        me.dialog.set_value("zahlungsart", "Barzahlung");
                    }
                }
            },
            {'fieldname': 'hv_bar_bezahlt', 'fieldtype': 'Check', 'label': 'HV Zahlung vor Ort', 'reqd': 0, 'default': 0, 'depends_on': 'eval:doc.bar_bezahlt==1'},
            {'fieldname': 'zahlungsart', 'fieldtype': 'Select', 'label': 'Zahlungsart', 'options': 'Barzahlung\nZahlungsterminal', 'reqd': 0,
                'hidden': 0,
                'read_only': 0,
                'default': 'Barzahlung',
                'depends_on': 'eval:doc.bar_bezahlt'
            },
            {'fieldname': 'massendruck', 'fieldtype': 'Check', 'label': 'Für Massendruck vormerken', 'reqd': 0, 'default': 0},
            {'fieldname': 'eigene_items', 'fieldtype': 'Check', 'label': 'Manuelle Artikel Auswahl', 'reqd': 0, 'default': 0, 'hidden': me.settings.manuelle_artikelauswahl ? 0:1},
            {
                label: "Rechnungs Artikel",
                fieldname: "rechnungs_artikel", 
                fieldtype: "Table", 
                cannot_add_rows: false,
                in_place_edit: false,
                depends_on: 'eval:doc.eigene_items',
                data: [],
                get_data: () => {
                    return [];
                },
                fields: [
                {
                    fieldtype:'Link',
                    fieldname:"item_code",
                    options: 'Item',
                    in_list_view: 1,
                    read_only: 0,
                    reqd: 1,
                    label: __('Item Code'),
                    change: function() {
                        if (this.get_value()) {
                            var rate_field = this.grid_row.on_grid_fields[2]
                            var qty_field = this.grid_row.on_grid_fields[1];
                            frappe.call({
                                method: "mvd.mvd.utils.manuelle_rechnungs_items.get_item_price",
                                args:{
                                        'item': this.get_value()
                                },
                                callback: function(r)
                                {
                                    rate_field.set_value(r.message.price);
                                    qty_field.set_value(1);
                                }
                            });
                        }
                    },
                    get_query: function() {
                        return { 'filters': { 'mitgliedschaftsspezifischer_artikel': 1 } };
                    }
                },
                {
                    fieldtype:'Int',
                    fieldname:"qty",
                    in_list_view: 1,
                    read_only: 1,
                    label: __('Qty'),
                    reqd: 1
                },
                {
                    fieldtype:'Currency',
                    fieldname:"rate",
                    in_list_view: 1,
                    read_only: 0,
                    label: __('Rate'),
                    reqd: 1
                }]
            }
        ]
    }

    call_primary_action() {
        var me = this;
        frappe.dom.freeze('Erstelle Rechnung...');
        frappe.call({
            method: "mvd.mvd.doctype.mitgliedschaft.mitgliedschaft.create_mitgliedschaftsrechnung",
            args: this.folgejahr ? this.get_mitgliedschafts_folgejahr_rechnungs_args():this.get_mitgliedschafts_rechnungs_args(),
            callback: function(r)
            {
                var jobname = r.message;
                let merge_refresher = setInterval(merge_refresher_handler, 3000, jobname);
                function merge_refresher_handler(jobname) {
                    frappe.call({
                    'method': "mvd.mvd.utils.is_job_already_running",
                        'args': {
                            'jobname': jobname
                        },
                        'callback': function(res) {
                            if (res.message === false) {
                                clearInterval(merge_refresher);
                                frappe.dom.unfreeze();
                                cur_frm.timeline.insert_comment(`Mitgliedschaftsrechnung erstellt${me.dialog.get_value('massendruck') == 1 ? ' (mit Massenlauf Vormerkung)':''}.`);
                                cur_frm.reload_doc();
                                if (me.dialog.get_value('massendruck') == 1) {
                                    frappe.msgprint("Die Rechnung wurde erstellt und für den Massenlauf vorgemerkt, Sie finden sie in den Anhängen.");
                                } else {
                                    frappe.msgprint("Die Rechnung wurde erstellt, Sie finden sie in den Anhängen.");
                                }
                            }
                        }
                    });
                }
            }
        });
    }

    get_mitgliedschafts_rechnungs_args() {
        return {
            'mitgliedschaft': cur_frm.doc.name,
            'bezahlt': this.dialog.get_value('bar_bezahlt') == 1 ? true:null,
            'zahlungsart': this.dialog.get_value('zahlungsart'),
            'attach_as_pdf': true,
            'submit': true,
            'hv_bar_bezahlt': this.dialog.get_value('hv_bar_bezahlt') == 1 ? true:null,
            'rechnungs_bankkonto': this.dialog.get_value('rechnungs_bankkonto'),
            'druckvorlage': this.dialog.get_value('druckvorlage'),
            'massendruck': this.dialog.get_value('massendruck') == 1 ? true:null,
            'eigene_items': this.dialog.get_value('eigene_items'),
            'rechnungs_artikel': this.dialog.get_value('rechnungs_artikel'),
            'as_bg_job': 1
        }
    }

    get_mitgliedschafts_folgejahr_rechnungs_args() {
        return {
            'mitgliedschaft': cur_frm.doc.name,
            'bezahlt': this.dialog.get_value('bar_bezahlt') == 1 ? true:null,
            'zahlungsart': this.dialog.get_value('zahlungsart'),
            'attach_as_pdf': true,
            'submit': true,
            'hv_bar_bezahlt': this.dialog.get_value('hv_bar_bezahlt') == 1 ? true:null,
            'rechnungs_bankkonto': this.dialog.get_value('rechnungs_bankkonto'),
            'druckvorlage': this.dialog.get_value('druckvorlage'),
            'massendruck': this.dialog.get_value('massendruck') == 1 ? true:null,
            'ignore_stichtage': true,
            'jahr': this.jahr,
            'eigene_items': this.dialog.get_value('eigene_items'),
            'rechnungs_artikel': this.dialog.get_value('rechnungs_artikel'),
            'as_bg_job': 1
        }
    }
}

mvd_dialoge.erstelle_spenden_rechnung = class ErstelleSpendenRechnung {
    constructor(opts) {
        this.druckvorlagen = opts.druckvorlagen;
        this.dialog =  new frappe.ui.Dialog({
            title: "Spenden-Rechnungs Erstellung",
            no_submit_on_enter: true,
            fields: [frappe.mvd.rechnungs_bankkonto_feld()].concat(this.get_fields()),
            primary_action_label: "Erstellen",
            primary_action: () => {
                this.dialog.hide();
                this.call_primary_action();
            }
        });

        
        this.dialog.$wrapper.find(".modal-dialog").css("width", `${opts.modal_width || '50'}%`);
        this.dialog.$wrapper.find(".modal-dialog").css("min-width", `${opts.modal_min_width || '700'}px`);
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", `${opts.modal_max_width || '1200'}px`);
        
        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: cur_frm.doc.sektion_id || null, // null zeigt alle an
            purpose: ["Text", "druck"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                parent_dialog.fields_dict.druckvorlage.set_value(row.druckvorlage || '');
            }
        });

        frappe.mvd.initialisiere_rechnungs_bankkonto(this.dialog, cur_frm.doc.sektion_id);
        this.dialog.show();
    }

    get_fields() {
        var me = this;
        let druckvorlagen = me.druckvorlagen;
        return [
            {'fieldname': 'betrag', 'fieldtype': 'Currency', 'label': 'Vorgeschlagener Betrag', 'reqd': 1, 'default': 0.0},
            {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 1, 'options': 'Druckvorlage', 'read_only': 0,
                'get_query': function() {
                    return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                }
            },
            {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"},
        ]
    }

    call_primary_action() {
        frappe.call({
            method: "mvd.mvd.doctype.fakultative_rechnung.fakultative_rechnung.create_hv_fr",
            args:{
                    'mitgliedschaft': cur_frm.doc.name,
                    'betrag_spende': this.dialog.get_value('betrag'),
                    'rechnungs_bankkonto': this.dialog.get_value('rechnungs_bankkonto'),
                    'druckvorlage': this.dialog.get_value('druckvorlage')
            },
            freeze: true,
            freeze_message: 'Erstelle Spendenrechnung...',
            callback: function(r)
            {
                cur_frm.timeline.insert_comment("Spendenrechnung " + r.message + " erstellt.");
                cur_frm.reload_doc();
                frappe.msgprint("Die Spendenrechnung wurde erstellt, Sie finden sie in den Anhängen.");
            }
        });
    }
}

mvd_dialoge.erstelle_hv_rechnung = class ErstelleHvRechnung {
    constructor(opts) {
        this.druckvorlagen = opts.druckvorlagen;
        this.dialog =  new frappe.ui.Dialog({
            title: "HV-Rechnungs Erstellung",
            no_submit_on_enter: true,
            fields: [frappe.mvd.rechnungs_bankkonto_feld()].concat(this.get_fields()),
            primary_action_label: "Erstellen",
            primary_action: () => {
                this.dialog.hide();
                this.call_primary_action();
            }
        });

        
        this.dialog.$wrapper.find(".modal-dialog").css("width", `${opts.modal_width || '50'}%`);
        this.dialog.$wrapper.find(".modal-dialog").css("min-width", `${opts.modal_min_width || '700'}px`);
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", `${opts.modal_max_width || '1200'}px`);
        
        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: cur_frm.doc.sektion_id || null, // null zeigt alle an
            purpose: ["Text", "druck"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                parent_dialog.fields_dict.druckvorlage.set_value(row.druckvorlage || '');
            }
        });

        frappe.mvd.initialisiere_rechnungs_bankkonto(this.dialog, cur_frm.doc.sektion_id);
        this.dialog.show();
    }

    get_fields() {
        var me = this;
        let druckvorlagen = me.druckvorlagen;
        return [
            {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 1, 'options': 'Druckvorlage', 'read_only': 0,
                'get_query': function() {
                    return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                }
            },
            {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"},
        ]
    }

    call_primary_action() {
        frappe.call({
            method: "mvd.mvd.doctype.fakultative_rechnung.fakultative_rechnung.create_hv_fr",
            args:{
                    'mitgliedschaft': cur_frm.doc.name,
                    'rechnungs_bankkonto': this.dialog.get_value('rechnungs_bankkonto'),
                    'druckvorlage': this.dialog.get_value('druckvorlage'),
                    'asap_print': true
            },
            freeze: true,
            freeze_message: 'Erstelle HV-Rechnung...',
            callback: function(r)
            {
                cur_frm.timeline.insert_comment("HV-Rechnung " + r.message + " erstellt.");
                cur_frm.reload_doc();
                frappe.msgprint("Die HV-Rechnung wurde erstellt, Sie finden sie in den Anhängen.");
            }
        });
    }
}

mvd_dialoge.erstelle_korrespondenz = class ErstelleKorrespondenz {
    constructor(opts) {
        this.druckvorlagen = opts.druckvorlagen;
        this.dialog =  new frappe.ui.Dialog({
            title: "Korrespondenz Erstellung",
            no_submit_on_enter: true,
            fields: this.get_fields(),
            primary_action_label: "Erstellen",
            primary_action: () => {
                this.dialog.hide();
                this.call_primary_action();
            }
        });

        
        this.dialog.$wrapper.find(".modal-dialog").css("width", `${opts.modal_width || '50'}%`);
        this.dialog.$wrapper.find(".modal-dialog").css("min-width", `${opts.modal_min_width || '700'}px`);
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", `${opts.modal_max_width || '1200'}px`);
        
        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: cur_frm.doc.sektion_id || null, // null zeigt alle an
            purpose: ["Text", "druck"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                parent_dialog.fields_dict.druckvorlage.set_value(row.druckvorlage || '');
            }
        });

        this.dialog.show();
    }

    get_fields() {
        var me = this;
        let druckvorlagen = me.druckvorlagen;
        return [
            {'fieldname': 'titel', 'fieldtype': 'Data', 'label': 'Titel', 'reqd': 1},
            {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 0, 'options': 'Druckvorlage', 'read_only': 0,
                'get_query': function() {
                    return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                }
            },
            {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"},
        ]
    }

    call_primary_action() {
        frappe.call({
            method: "mvd.mvd.doctype.mitgliedschaft.utils.create_korrespondenz",
            args:{
                    'mitgliedschaft': cur_frm.doc.name,
                    'druckvorlage': this.dialog.get_value('druckvorlage') || 'keine',
                    'titel': this.dialog.get_value('titel')
            },
            freeze: true,
            freeze_message: 'Erstelle Korrespondenz...',
            callback: function(r)
            {
                frappe.set_route("Form", "Korrespondenz", r.message);
            }
        });
    }
}

mvd_dialoge.erstelle_kuendigung = class ErstelleKuendigung {
    constructor(opts) {
        this.sektion_settings = opts.sektion_settings;
        this.druckvorlagen = opts.druckvorlagen;
        this.dialog =  new frappe.ui.Dialog({
            title: "Kündigung erfassen",
            no_submit_on_enter: true,
            fields: this.get_fields(),
            primary_action_label: "Erfassen",
            primary_action: () => {
                this.dialog.hide();
                this.call_primary_action();
            }
        });

        
        this.dialog.$wrapper.find(".modal-dialog").css("width", `${opts.modal_width || '50'}%`);
        this.dialog.$wrapper.find(".modal-dialog").css("min-width", `${opts.modal_min_width || '700'}px`);
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", `${opts.modal_max_width || '1200'}px`);
        
        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: cur_frm.doc.sektion_id || null, // null zeigt alle an
            purpose: ["Text", "druck"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                parent_dialog.fields_dict.druckvorlage.set_value(row.druckvorlage || '');
            }
        });

        this.dialog.show();
    }

    get_fields() {
        var me = this;
        let sektion_settings = me.sektion_settings;
        let druckvorlagen = me.druckvorlagen;
        
        if (sektion_settings) {
            var kuendigungs_stichtag = frappe.datetime.str_to_obj(sektion_settings.kuendigungs_stichtag);
            var ks_month = kuendigungs_stichtag.getMonth();
            var ks_day = kuendigungs_stichtag.getDate();
            
            var kuendigungs_referenzdatum = frappe.datetime.str_to_obj(frappe.datetime.now_date());
            var default_grund = '';
            var abw_grund = '';
            
            cur_frm.doc.status_change.forEach(function(entry) {
                if (entry.status_neu == 'Online-Kündigung') {
                    if (entry.grund){
                        if (entry.grund.includes("Andere Gründe")&&entry.idx == cur_frm.doc.status_change.length) {
                            default_grund = 'Andere Gründe';
                            if (entry.grund.split("Andere Gründe: ").length > 1) {
                                abw_grund = entry.grund.split("Andere Gründe: ")[1];
                            }
                            kuendigungs_referenzdatum = frappe.datetime.str_to_obj(entry.datum);
                        } else if (entry.idx == cur_frm.doc.status_change.length) {
                            if (entry.grund) {
                                default_grund = entry.grund;
                                kuendigungs_referenzdatum = frappe.datetime.str_to_obj(entry.datum);
                            } else {
                                default_grund = 'Keine Angabe';
                                kuendigungs_referenzdatum = frappe.datetime.str_to_obj(entry.datum);
                            }
                        }
                    } else if (entry.idx == cur_frm.doc.status_change.length) {
                        if (entry.grund) {
                            default_grund = entry.grund;
                            kuendigungs_referenzdatum = frappe.datetime.str_to_obj(entry.datum);
                        } else {
                            default_grund = 'Keine Angabe';
                            kuendigungs_referenzdatum = frappe.datetime.str_to_obj(entry.datum);
                        }
                    }
                }
            });
            
            var kuendigungs_referenzdatum_month = kuendigungs_referenzdatum.getMonth();
            var kuendigungs_referenzdatum_day = kuendigungs_referenzdatum.getDate();
            
            var fristgerecht = true;
            
            if (kuendigungs_referenzdatum_month > ks_month) {
                fristgerecht = false;
            } else {
                if (kuendigungs_referenzdatum_month == ks_month) {
                    if (kuendigungs_referenzdatum_day > ks_day) {
                        fristgerecht = false;
                    }
                }
            }
            
            if (fristgerecht) {
                var field_list = [
                    {'fieldname': 'kuendigung_am', 'fieldtype': 'Date', 'label': 'Kündigung eingegangen am', 'reqd': 1, 'default': frappe.datetime.now_date()},
                    {'fieldname': 'datum', 'fieldtype': 'Date', 'label': 'Kündigung erfolgt per', 'reqd': 1, 'default': cur_frm.doc.kuendigung ? cur_frm.doc.kuendigung:frappe.datetime.year_end()},
                    {'fieldname': 'grund', 'fieldtype': 'Select', 'label': 'Kündigungsgrund', 'reqd': 1, 'options': 'Wohneigentum gekauft habe\nins Altersheim/Genossenschaft umziehe\nkeine Probleme mit dem Vermieter habe\nder Mitgliederbeitrag zu hoch ist\nmit den MV-Dienstleistungen nicht zufrieden bin\nmit den MV-Positionen nicht einverstanden bin\neine andere Rechtsschutzversicherung erworben habe\nAndere Gründe\nKeine Angabe', 'default': default_grund, 'change': function() {
                            if (cur_dialog.fields_dict.grund.get_value() == 'Andere Gründe') {
                                cur_dialog.fields_dict.abw_grund.df.hidden = 0;
                                cur_dialog.fields_dict.abw_grund.refresh();
                            } else {
                                cur_dialog.fields_dict.abw_grund.df.hidden = 1;
                                cur_dialog.fields_dict.abw_grund.refresh();
                            }
                        }
                    },
                    {'fieldname': 'abw_grund', 'fieldtype': 'Data', 'label': 'Andere Gründe', 'hidden': default_grund.includes("Andere Gründe") ? 0:1, 'default': abw_grund},
                    {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 1, 'options': 'Druckvorlage',
                        'get_query': function() {
                            return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                        }
                    },
                    {'fieldname': 'massenlauf', 'fieldtype': 'Check', 'label': 'Für Massenlauf vormerken', 'default': 1},
                    {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"}
                ];
            } else {
                var field_list = [
                    {'fieldname': 'html_info', 'fieldtype': 'HTML', 'options': '<p style="color: red;">Achtung: Kündigungsfrist verpasst!</p>'},
                    {'fieldname': 'kuendigung_am', 'fieldtype': 'Date', 'label': 'Kündigung eingegangen am', 'reqd': 1, 'default': frappe.datetime.now_date()},
                    {'fieldname': 'datum', 'fieldtype': 'Date', 'label': 'Kündigung erfolgt per', 'reqd': 1, 'default': frappe.datetime.add_months(frappe.datetime.year_end(), 12), 'read_only': 1},
                    {'fieldname': 'grund', 'fieldtype': 'Select', 'label': 'Kündigungsgrund', 'reqd': 1, 'options': 'Wohneigentum gekauft habe\nins Altersheim/Genossenschaft umziehe\nkeine Probleme mit dem Vermieter habe\nder Mitgliederbeitrag zu hoch ist\nmit den MV-Dienstleistungen nicht zufrieden bin\nmit den MV-Positionen nicht einverstanden bin\neine andere Rechtsschutzversicherung erworben habe\nAndere Gründe', 'default': default_grund, 'change': function() {
                            if (cur_dialog.fields_dict.grund.get_value() == 'Andere Gründe') {
                                cur_dialog.fields_dict.abw_grund.df.hidden = 0;
                                cur_dialog.fields_dict.abw_grund.refresh();
                            } else {
                                cur_dialog.fields_dict.abw_grund.df.hidden = 1;
                                cur_dialog.fields_dict.abw_grund.refresh();
                            }
                        }
                    },
                    {'fieldname': 'abw_grund', 'fieldtype': 'Data', 'label': 'Andere Gründe', 'hidden': default_grund.includes("Andere Gründe") ? 0:1, 'default': abw_grund},
                    {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 1, 'options': 'Druckvorlage',
                        'get_query': function() {
                            return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                        }
                    },
                    {'fieldname': 'massenlauf', 'fieldtype': 'Check', 'label': 'Für Massenlauf vormerken', 'default': 1},
                    {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"}
                ];
            }
            if (fristgerecht) {
                field_list.unshift({'fieldname': 'html_info', 'fieldtype': 'HTML', 'hidden': 1,
                    'options': '<p style="color: red;">Achtung: Kündigungsfrist verpasst!</p>'});
            }
            var datum_index = field_list.findIndex(function(field) {
                return field.fieldname == 'datum';
            });
            field_list.splice(datum_index + 1, 0, {
                'fieldname': 'kulanz', 'fieldtype': 'Check', 'label': 'Kulanz anwenden',
                'default': 0, 'hidden': fristgerecht ? 1 : 0,
                'change': function() {
                    me.pruefe_kuendigungsfrist();
                }
            });
            field_list.find(function(field) {
                return field.fieldname == 'kuendigung_am';
            }).change = function() {
                me.pruefe_kuendigungsfrist();
            };
            return field_list
        }
    }

    pruefe_kuendigungsfrist() {
        if (!this.dialog || !this.dialog.get_value('kuendigung_am')) {
            return;
        }
        var eingangsdatum = frappe.datetime.str_to_obj(this.dialog.get_value('kuendigung_am'));
        var stichtag = frappe.datetime.str_to_obj(this.sektion_settings.kuendigungs_stichtag);
        var fristgerecht = eingangsdatum.getMonth() < stichtag.getMonth() ||
            (eingangsdatum.getMonth() == stichtag.getMonth() && eingangsdatum.getDate() <= stichtag.getDate());
        var fields = this.dialog.fields_dict;
        var kulanz = !fristgerecht && fields.kulanz.get_value() == 1;
        var datum = fields.datum.get_value();
        fields.html_info.df.hidden = fristgerecht ? 1 : 0;
        fields.html_info.refresh();
        fields.kulanz.df.hidden = fristgerecht ? 1 : 0;
        fields.kulanz.value = kulanz ? 1 : 0;
        fields.kulanz.refresh();
        fields.kulanz.set_input(kulanz ? 1 : 0);
        fields.datum.df.read_only = !fristgerecht && !kulanz ? 1 : 0;
        if (!kulanz) {
            datum = fristgerecht ?
                (cur_frm.doc.kuendigung || frappe.datetime.year_end()) :
                frappe.datetime.add_months(frappe.datetime.year_end(), 12);
        }
        fields.datum.value = datum;
        fields.datum.refresh();
        fields.datum.set_input(datum);
    }

    call_primary_action() {
        var _grund = this.dialog.get_value('grund') ? this.dialog.get_value('grund'):'Ohne Begründung'
        if (this.dialog.get_value('grund') == 'Andere Gründe') {
            _grund = this.dialog.get_value('grund') + ": " + this.dialog.get_value('abw_grund');
        }
        var datum = this.dialog.get_value('datum');
        frappe.call({
            method: "mvd.mvd.doctype.mitgliedschaft.mitgliedschaft.make_kuendigungs_prozess",
            args:{
                    'mitgliedschaft': cur_frm.doc.name,
                    'kuendigung_am': this.dialog.get_value('kuendigung_am'),
                    'datum_kuendigung': this.dialog.get_value('datum'),
                    'massenlauf': this.dialog.get_value('massenlauf'),
                    'druckvorlage': this.dialog.get_value('druckvorlage'),
                    'grund': _grund
            },
            freeze: true,
            freeze_message: 'Erstelle Kündigung inkl. Bestätigung...',
            callback: function(r)
            {
                cur_frm.reload_doc();
                cur_frm.timeline.insert_comment("Kündigung");
                var meldung = "Die Kündigung wurde per " + frappe.datetime.str_to_user(datum) + " erfasst.<br>Die Kündigungsbestätigung finden Sie in den Anhängen.";
                var res = (r.message && r.message.abgebrochen) ? r.message : {'abgebrochen': [], 'nicht_abgebrochen': []};
                if (res.abgebrochen.length > 0) {
                    meldung += "<br><br>Abgebrochene Rechnungen: " + res.abgebrochen.map(frappe.utils.escape_html).join(', ');
                }
                if (res.nicht_abgebrochen.length > 0) {
                    meldung += "<br><br><b>Nicht abgebrochen (bitte manuell prüfen):</b><br>" + res.nicht_abgebrochen.map(frappe.utils.escape_html).join('<br>');
                }
                frappe.msgprint(meldung, 'Kündigung');
            }
        });
    }
}

mvd_dialoge.erstelle_sonstiges_rechnung = class ErstelleSonstigesRechnung {
    constructor(opts) {
        this.dt_scope = opts.dt_scope || "Mitgliedschaft";
        this.druckvorlagen = opts.druckvorlagen;
        this.dialog =  new frappe.ui.Dialog({
            title: "Rechnungs Erstellung (Sonstiges)",
            no_submit_on_enter: true,
            fields: [frappe.mvd.rechnungs_bankkonto_feld()].concat(this.get_fields()),
            primary_action_label: "Erstellen",
            primary_action: () => {
                this.dialog.hide();
                this.call_primary_action();
            }
        });

        
        this.dialog.$wrapper.find(".modal-dialog").css("width", `${opts.modal_width || '50'}%`);
        this.dialog.$wrapper.find(".modal-dialog").css("min-width", `${opts.modal_min_width || '700'}px`);
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", `${opts.modal_max_width || '1200'}px`);

        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: cur_frm.doc.sektion_id || null, // null zeigt alle an
            purpose: ["Text", "druck"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                parent_dialog.fields_dict.druckvorlage.set_value(row.druckvorlage || '');
            }
        });

        frappe.mvd.initialisiere_rechnungs_bankkonto(this.dialog, cur_frm.doc.sektion_id, true);
        this.dialog.show();
    }

    get_fields() {
        var me = this;
        let druckvorlagen = me.druckvorlagen;
        if (me.dt_scope == "Mitgliedschaft") {
            return [
                {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 1, 'options': 'Druckvorlage', 'read_only': 0,
                    'get_query': function() {
                        return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                    }
                },
                {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"},
                {'fieldname': 'bar_bezahlt', 'fieldtype': 'Check', 'label': 'Zahlung vor Ort', 'reqd': 0, 'default': 0, 'hidden': 0,
                    'change': function() {
                        if (me.dialog.get_value('bar_bezahlt') == 1) {
                            me.dialog.set_value("zahlungsart", "Barzahlung");
                        }
                    }
                },
                {'fieldname': 'zahlungsart', 'fieldtype': 'Select', 'label': 'Zahlungsart', 'options': 'Barzahlung\nZahlungsterminal', 'reqd': 0,
                    'hidden': 0,
                    'read_only': 0,
                    'default': 'Barzahlung',
                    'depends_on': 'eval:doc.bar_bezahlt'
                },
                {'fieldname': 'ohne_betrag', 'fieldtype': 'Check', 'label': 'Betrag ausblenden', 'reqd': 0, 'default': 0, 'hidden': 0},
                {'fieldname': 'eigene_items', 'fieldtype': 'Check', 'label': 'Manuelle Artikel Auswahl', 'reqd': 0, 'default': 1, 'read_only': 1},
                {'fieldname': 'ignore_pricing_rule', 'fieldtype': 'Check', 'label': 'Preisregeln ignorieren', 'reqd': 0, 'default': 0, 'read_only': 0},
                {
                    label: "Rechnungs Artikel",
                    fieldname: "rechnungs_artikel", 
                    fieldtype: "Table", 
                    description: 'Die Preise der untenstehenden Tabelle werden nur im Zusammenhang mit "Preisregel ignorieren" verwendet.',
                    cannot_add_rows: false,
                    in_place_edit: false,
                    reqd: 1,
                    data: [],
                    get_data: () => {
                        return [];
                    },
                    fields: [
                    {
                        fieldtype:'Link',
                        fieldname:"item_code",
                        options: 'Item',
                        in_list_view: 1,
                        read_only: 0,
                        reqd: 1,
                        label: __('Item Code'),
                        change: function() {
                            if (this.get_value()) {
                                if (this.section) {
                                    var rate_field = this.section.fields_dict.rate;
                                    var qty_field = this.section.fields_dict.qty;
                                    var description_field = this.section.fields_dict.description;
                                } else {
                                    var rate_field = this.grid_row.on_grid_fields[2];
                                    var qty_field = this.grid_row.on_grid_fields[1];
                                    var description_field = this.grid_row.on_grid_fields[3];
                                }
                                frappe.call({
                                    method: "mvd.mvd.utils.manuelle_rechnungs_items.get_item_price",
                                    args:{
                                            'item': this.get_value()
                                    },
                                    callback: function(r)
                                    {
                                        rate_field.set_value(r.message.price);
                                        description_field.set_value(r.message.description);
                                        qty_field.set_value(1);
                                    }
                                });
                            }
                        },
                        get_query: function() {
                            return { 'filters': { 'mitgliedschaftsspezifischer_artikel': 0 } };
                        }
                    },
                    {
                        fieldtype:'Int',
                        fieldname:"qty",
                        in_list_view: 1,
                        read_only: 0,
                        label: __('Qty'),
                        reqd: 1
                    },
                    {
                        fieldtype:'Currency',
                        fieldname:"rate",
                        in_list_view: 1,
                        read_only: 0,
                        label: __('Rate'),
                        reqd: 1
                    },
                    {
                        fieldtype:'Text Editor',
                        fieldname:"description",
                        in_list_view: 1,
                        read_only: 0,
                        label: __('Description'),
                        reqd: 0
                    }]
                }
            ]
        } else {
            return [
                {'fieldname': 'druckvorlage', 'fieldtype': 'Link', 'label': 'Druckvorlage', 'reqd': 1, 'options': 'Druckvorlage', 'read_only': 0,
                    'get_query': function() {
                        return { 'filters': { 'name': ['in', eval(druckvorlagen.alle_druckvorlagen)] } };
                    }
                },
                {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"},
                {'fieldname': 'bar_bezahlt', 'fieldtype': 'Check', 'label': 'Zahlung vor Ort', 'reqd': 0, 'default': 0, 'hidden': 0,
                    'change': function() {
                        if (me.dialog.get_value('bar_bezahlt') == 1) {
                            me.dialog.set_value("zahlungsart", "Barzahlung");
                        }
                    }
                },
                {'fieldname': 'zahlungsart', 'fieldtype': 'Select', 'label': 'Zahlungsart', 'options': 'Barzahlung\nZahlungsterminal', 'reqd': 0,
                    'hidden': 0,
                    'read_only': 0,
                    'default': 'Barzahlung',
                    'depends_on': 'eval:doc.bar_bezahlt'
                },
                {'fieldname': 'ohne_betrag', 'fieldtype': 'Check', 'label': 'Betrag ausblenden', 'reqd': 0, 'default': 0, 'hidden': 0},
                {'fieldname': 'eigene_items', 'fieldtype': 'Check', 'label': 'Manuelle Artikel Auswahl', 'reqd': 0, 'default': 1, 'read_only': 1},
                {'fieldname': 'ignore_pricing_rule', 'fieldtype': 'Check', 'label': 'Preisregeln ignorieren', 'reqd': 0, 'default': 0, 'read_only': 0},
                {
                    label: "Rechnungs Artikel",
                    fieldname: "rechnungs_artikel", 
                    fieldtype: "Table", 
                    description: 'Die Preise der untenstehenden Tabelle werden nur im Zusammenhang mit "Preisregel ignorieren" verwendet.',
                    cannot_add_rows: false,
                    in_place_edit: false,
                    reqd: 1,
                    data: [],
                    get_data: () => {
                        return [];
                    },
                    fields: [
                    {
                        fieldtype:'Link',
                        fieldname:"item_code",
                        options: 'Item',
                        in_list_view: 1,
                        read_only: 0,
                        reqd: 1,
                        label: __('Item Code'),
                        change: function() {
                            if (this.get_value()) {
                                if (this.section) {
                                    var rate_field = this.section.fields_dict.rate;
                                    var qty_field = this.section.fields_dict.qty;
                                } else {
                                    var rate_field = this.grid_row.on_grid_fields[2];
                                    var qty_field = this.grid_row.on_grid_fields[1];
                                }
                                frappe.call({
                                    method: "mvd.mvd.utils.manuelle_rechnungs_items.get_item_price",
                                    args:{
                                            'item': this.get_value(),
                                            'customer_customer': cur_frm.doc.kunde_kunde
                                    },
                                    callback: function(r)
                                    {
                                        rate_field.set_value(r.message.price);
                                        qty_field.set_value(1);
                                    }
                                });
                            }
                        },
                        get_query: function() {
                            return { 'filters': { 'mitgliedschaftsspezifischer_artikel': 0 } };
                        }
                    },
                    {
                        fieldtype:'Int',
                        fieldname:"qty",
                        in_list_view: 1,
                        read_only: 0,
                        label: __('Qty'),
                        reqd: 1
                    },
                    {
                        fieldtype:'Currency',
                        fieldname:"rate",
                        in_list_view: 1,
                        read_only: 0,
                        label: __('Rate'),
                        reqd: 1
                    },
                    {
                        fieldtype:'Text Editor',
                        fieldname:"description",
                        in_list_view: 0,
                        read_only: 0,
                        label: __('Description'),
                        reqd: 0,
                        description: 'Dieses Feld soll nur beschrieben werden, wenn der Standard-Artikel-Text überschrieben werden soll.',
                    }]
                }
            ]
        }
    }

    call_primary_action() {
        frappe.call({
            method: "mvd.mvd.utils.sonstige_rechnungen.create_rechnung_sonstiges",
            args: this.get_primary_action_args(),
            freeze: true,
            freeze_message: 'Erstelle Rechnung (Sonstiges)...',
            callback: function(r)
            {
                cur_frm.reload_doc();
                cur_frm.timeline.insert_comment("Rechnung (Sonstiges) " + r.message + " erstellt.");
                frappe.msgprint("Die Rechnung wurde erstellt, Sie finden sie in den Anhängen.");
            }
        });
    }

    get_primary_action_args() {
        if (this.dt_scope == "Mitgliedschaft") {
            return {
                'sektion': cur_frm.doc.sektion_id,
                'mitgliedschaft': cur_frm.doc.name,
                'bezahlt': this.dialog.get_value('bar_bezahlt') == 1 ? true:null,
                'zahlungsart': this.dialog.get_value('zahlungsart'),
                'attach_as_pdf': true,
                'submit': true,
                'rechnungs_bankkonto': this.dialog.get_value('rechnungs_bankkonto'),
                'druckvorlage': this.dialog.get_value('druckvorlage'),
                'rechnungs_artikel': this.dialog.get_value('rechnungs_artikel'),
                'ohne_betrag': this.dialog.get_value('ohne_betrag') == 1 ? true:null,
                'ignore_pricing_rule': this.dialog.get_value('ignore_pricing_rule') == 1 ? true:null
            }
        } else {
            return {
                'sektion': cur_frm.doc.sektion_id,
                'kunde': cur_frm.doc.name,
                'bezahlt': this.dialog.get_value('bar_bezahlt') == 1 ? true:null,
                'zahlungsart': this.dialog.get_value('zahlungsart'),
                'attach_as_pdf': true,
                'submit': true,
                'rechnungs_bankkonto': this.dialog.get_value('rechnungs_bankkonto'),
                'druckvorlage': this.dialog.get_value('druckvorlage'),
                'rechnungs_artikel': this.dialog.get_value('rechnungs_artikel'),
                'ohne_betrag': this.dialog.get_value('ohne_betrag') == 1 ? true:null,
                'mv_mitgliedschaft': cur_frm.doc.mv_mitgliedschaft,
                'ignore_pricing_rule': this.dialog.get_value('ignore_pricing_rule') == 1 ? true:null
            }
        }
    }
}

mvd_dialoge.erstelle_rsv_mitglied = class ErstelleRSVMitglied {
    constructor(opts) {
        this.dialog =  new frappe.ui.Dialog({
            title: "RSV-Mitglied Erstellung",
            fields: this.get_fields(opts),
            primary_action_label: "Erstellen",
            primary_action: () => {
                this.dialog.hide();
                this.call_primary_action(opts);
            }
        });

        this.dialog.show();
    }

    get_fields(opts) {
        var me = this;
        return [
            {'fieldname': 'mandat_typ', 'fieldtype': 'Select', 'label': 'Mandattyp', 'reqd': 1, 'options': 'Provisorisch EM\nProvisorisch GM'},
            {'fieldname': 'strasse', 'fieldtype': 'Data', 'label': 'Strasse', 'reqd': 1, 'default': opts.objekt_strasse},
            {'fieldname': 'hausnummer', 'fieldtype': 'Data', 'label': 'Hausnummer', 'reqd': 1, 'default': opts.objekt_hausnummer},
            {'fieldname': 'nr_zusatz', 'fieldtype': 'Data', 'label': 'Hausnummer Zusatz', 'reqd': 0, 'default': opts.objekt_nummer_zu},
            {'fieldname': 'plz', 'fieldtype': 'Data', 'label': 'PLZ', 'reqd': 1, 'default': opts.objekt_plz},
            {'fieldname': 'ort', 'fieldtype': 'Data', 'label': 'Ort', 'reqd': 1, 'default': opts.objekt_ort},
            {'fieldname': 'mv_mitgliedschaft', 'fieldtype': 'Data', 'label': 'Mitgliedschaft', 'reqd': 0, 'hidden': 1, 'default': opts.mv_mitgliedschaft},
            {'fieldname': 'faktura_kunde', 'fieldtype': 'Data', 'label': 'Kunde', 'reqd': 0, 'hidden': 1, 'default': opts.faktura_kunde}
        ]
    }

    get_template_from_type() {
        var me = this;
        var templates = {
            'Provisorisch EM': 'Schadenanzeige EM',
            'Provisorisch GM': 'Schadenanzeige GM'
        }
        return templates[me.dialog.get_value('mandat_typ')]
    }

    call_primary_action(opts) {
        var me = this;
        frappe.call({
            method: "mvd.mvd.doctype.rsvmitglied.rsvmitglied.create_rsv_mitglied",
            args: me.dialog.get_values(),
            freeze: true,
            freeze_message: 'Erstelle RSV-Mitglied...',
            callback: function(rsv_response)
            {
                frappe.call({
                    method: "mvd.mvd.utils.document_template_handler.use_template",
                    args:{
                            template: me.get_template_from_type(),
                            source_doc: cur_frm.doc.name,
                            source_dt: cur_frm.doctype,
                            save_output_to: [[cur_frm.doctype, cur_frm.doc.name]],
                            filename: `${me.get_template_from_type()}_${rsv_response.message}.odt`
                    },
                    freeze: true,
                    freeze_message: 'Erstelle Schadenanzeige...',
                    callback: function(template_response)
                    {
                        if (opts.beratung) {
                            frappe.db.set_value(cur_frm.doctype, cur_frm.doc.name, 'rsv_mitglied', rsv_response.message).then(() => {
                                cur_frm.reload_doc();
                                frappe.msgprint(`Das RSV-Mitglied (<a href="/desk#Form/RSVMitglied/${rsv_response.message}">${rsv_response.message}</a>) wurde erstellt. Bitte Schadenanzeige herunterladen, öffnen, ergänzen, drucken und vom Mitglied unterschreiben und durch Administation einscannen lassen.`);
                            });
                        } else {
                            cur_frm.reload_doc();
                            frappe.msgprint(`Das RSV-Mitglied (<a href="/desk#Form/RSVMitglied/${rsv_response.message}">${rsv_response.message}</a>) wurde erstellt. Bitte Schadenanzeige herunterladen, öffnen, ergänzen, drucken und vom Mitglied unterschreiben und durch Administation einscannen lassen.`);
                        }
                    }
                });
            }
        });
    }
}

mvd_dialoge.open_text_und_dokumentenvorlagen = class OpenTextUndDokumentenVorlagen {
    constructor(opts={}) {
        this.dt_scope = opts.dt_scope || "Mitgliedschaft";
        this.dialog =  new frappe.ui.Dialog({
            title: "Auswahl Text- oder Dokumentenvorlage",
            no_submit_on_enter: true,
            fields: this.get_fields(),
            primary_action_label: "Schliessen",
            primary_action: () => {
                this.dialog.hide();
            },
            secondary_action: false
        });

        
        this.dialog.$wrapper.find(".modal-dialog").css("width", `${opts.modal_width || '50'}%`);
        this.dialog.$wrapper.find(".modal-dialog").css("min-width", `${opts.modal_min_width || '700'}px`);
        this.dialog.$wrapper.find(".modal-dialog").css("max-width", `${opts.modal_max_width || '1200'}px`);

        new mvd_vorlagen_baum.ui.VorlagenBaumNavigator({
            wrapper: this.dialog.fields_dict.vorlagenbaum_html.$wrapper,
            parent_dialog: this.dialog,
            sektion_id: cur_frm ? cur_frm.doc.sektion_id:this.get_default_sektion() || null,
            purpose: ["Text", "dokument"], // null zeigt alle an (null, email, druck, dokument oder Text)
            on_select: function(selection, details, row, parent_dialog) {
                if (parent_dialog) {
                    parent_dialog.hide();
                }
                if (selection.selection_doctype == 'Dokumentenvorlage') {
                    frappe.call({
                        method: "mvd.mvd.utils.document_template_handler.use_template",
                        args:{
                                template: selection.selection_name,
                                source_doc: cur_frm.doc.name,
                                source_dt: cur_frm.doctype,
                                save_output_to: [[cur_frm.doctype, cur_frm.doc.name]],
                                filename: `${selection.selection_name}_${cur_frm.doc.name}.odt`
                        },
                        freeze: true,
                        freeze_message: `Erstelle ${selection.selection_name}...`,
                        callback: function(template_response)
                        {
                            cur_frm.reload_doc();
                        }
                    });
                }
            }
        });

        this.dialog.show();
    }

    get_fields() {
        var me = this;
        return [
            {'fieldtype': "HTML", 'fieldname': "vorlagenbaum_html"}
        ]
    }

    get_default_sektion() {
        frappe.call({
            method: "mvd.mvd.utils.mvd_bootinfo.get_default_sektion",
            callback: (r) => {
                if (r.message) return r.message
                return null
            }
        });
    }
}


frappe.provide('frappe.mvd.get_swisstopo_url');
frappe.mvd.get_swisstopo_url = function(ADR_EGAID) {
    frappe.call({
        method: "mvd.mvd.doctype.amtliches_gebaeudeverzeichnis.amtliches_gebaeudeverzeichnis.get_swisstopo_url",
        args: {
            ADR_EGAID:ADR_EGAID
        },
        callback: (r) => {
            var url = r.message;
            window.open(url, '_blank');
        }
    });
}

// Gemeinsame Nextcloud-Ansicht für Mitgliedschaft, Aktivitaet und RSVMitglied.
frappe.provide('frappe.mvd');
frappe.mvd.render_nextcloud_files_tree = function(frm) {
    const mitglied = frm.doc.doctype === 'Mitgliedschaft' ? (frm.is_new() ? null : frm.doc.name) : frm.doc.mv_mitgliedschaft;
    const sektion = frm.doc.sektion_id;
    const rsvmitglied = frm.doc.doctype === 'RSVMitglied' && !frm.is_new() ? frm.doc.name : null;
    const request_id = (frm._nextcloud_request_id || 0) + 1;
    frm._nextcloud_request_id = request_id;
    if (!frm.fields_dict.nextcloud_html) {
        return Promise.resolve();
    }
    const $wrapper = $(frm.fields_dict.nextcloud_html.wrapper);
    $wrapper.find('.nextcloud-tree, .nextcloud-toolbar').empty();
    frm._nextcloud_tree = null;
    frm.set_df_property('section_nextcloud', 'hidden', 1);
    if ((!mitglied && !rsvmitglied) || !sektion || (frm.doc.doctype === 'RSVMitglied' && frm.is_new())) {
        return Promise.resolve();
    }
    return frappe.db.get_value('Sektion', sektion, 'nc_enabled')
    .then(r => {
        if (frm._nextcloud_request_id !== request_id || !r.message || r.message.nc_enabled != 1) {
            return;
        }

        frm.set_df_property('section_nextcloud', 'hidden', 0);
        const $tree_el = $wrapper.find(".nextcloud-tree");
        $tree_el.empty();

        frm._nextcloud_tree = new frappe.ui.Tree({
            parent: $tree_el,
            label: "Files",
            method: "mvd.mvd.utils.nextcloud.list_children_tree",
            args: {
                sektion: sektion,
                mitglied: mitglied,
                rsvmitglied: rsvmitglied
            },
            get_label: function(node) {
                return node.title || node.label;
            },
            show: true,
            toolbar:  [
                {
                    label:__("In NextCloud öffnen"),
                    condition: function(node) {
                        const d = node.data || node;
                        if (d.data) {
                            if (d.data.type === "folder") {
                                return true
                            }
                        }
                        return false
                    },
                    click: function(node) {
                        const d = node.data || node;
                        if (d.data) {
                            window.open(d.data.nc_link, "_blank", "noopener");
                        }
                    },
                    btnClass: "hidden-xs",
                    dont_trigger_refresh: true
                }
            ],
            on_click(node) {
                const d = node.data || node;
                if (d.data) {
                    const node_data = d.data;
                    if (node_data.type === "file") {
                        window.open(`${node_data.nc_link}&openfile=true`, "_blank", "noopener");
                    }
                }
            }
        });

        const $toolbar = $wrapper.find(".nextcloud-toolbar");

        $toolbar.empty();

        $toolbar.css({
            display: "flex",
            gap: "5px",
            "align-items": "center",
            "margin-bottom": "10px"
        });

        $('<button type="button" class="btn btn-xs btn-default"><i class="fa fa-folder-open"></i> Alle Ordner öffnen</button>')
            .appendTo($toolbar)
            .on("click", function() {
                frappe.mvd.render_nextcloud_files_tree(frm).then(function() {
                    return frappe.mvd.expand_all_nextcloud_folders(frm);
                });
            });

        $('<button type="button" class="btn btn-xs btn-default"><i class="fa fa-external-link"></i> NextCloud öffnen</button>')
            .appendTo($toolbar)
            .on("click", function() {
                frappe.mvd.open_nextcloud_root(sektion, mitglied, rsvmitglied);
            });
    });
};

frappe.mvd.expand_all_nextcloud_folders = function(frm) {
    const tree = frm._nextcloud_tree;

    if (!tree || !tree.root_node) {
        return;
    }

    function get_children(node) {
        return Object.values(tree.nodes).filter(function(child) {
            const parent_label =
                child.data && child.data.parent_label
                    ? child.data.parent_label
                    : child.parent_label;

            return parent_label === node.label;
        });
    }

    function expand_recursive(node) {
        return new Promise(function(resolve) {
            // Datei / Leaf
            if (!node.expandable) {
                resolve();
                return;
            }

            function process_node() {
                // Ordner visuell öffnen
                if (!node.expanded) {
                    tree.expand_node(node, false);
                }

                const children = get_children(node);

                Promise.all(
                    children.map(function(child) {
                        return expand_recursive(child);
                    })
                ).then(resolve);
            }

            // Children noch nicht von Nextcloud geladen
            if (!node.loaded) {
                tree.load_children(node);

                const wait = setInterval(function() {
                    if (node.loaded) {
                        clearInterval(wait);
                        process_node();
                    }
                }, 50);
            } else {
                process_node();
            }
        });
    }

    return expand_recursive(tree.root_node);
};

frappe.mvd.open_nextcloud_root = function(sektion, mitglied, rsvmitglied) {
    if (!sektion || (!mitglied && !rsvmitglied)) {
        frappe.msgprint(__('Keine Sektion oder Mitgliedschaft vorhanden.'));
        return;
    }

    frappe.call({
        method: 'mvd.mvd.utils.nextcloud.get_mitglied_ui_url',
        args: {
            sektion: sektion,
            mitgliedschaft: mitglied,
            rsvmitglied: rsvmitglied
        },
        callback: function(r) {
            if (r.message) {
                window.open(r.message, '_blank', 'noopener');
            } else {
                frappe.msgprint(__('Nextcloud-URL konnte nicht ermittelt werden.'));
            }
        }
    });
};
