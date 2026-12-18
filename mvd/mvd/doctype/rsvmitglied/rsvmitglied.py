# -*- coding: utf-8 -*-
# Copyright (c) 2026, libracore and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
from frappe.utils import cint
from frappe.utils.data import today, formatdate
from frappe.utils.background_jobs import enqueue
from frappe.email.doctype.email_template.email_template import get_email_template
from frappe.utils import get_url_to_form, get_url
from frappe.utils.file_manager import get_file_path
from frappe.core.doctype.communication.email import make
from frappe.utils.password import get_decrypted_password
from frappe import sendmail
from frappe.utils import now
import pyzipper
import io
import os
import zipfile
import requests
from urllib.parse import unquote, urlparse
from mvd.mvd.doctype.druckvorlage.druckvorlage import get_doc_from_ctx
from html import escape
from mvd.mvd.doctype.rsvmandat.rsvmandat import count_aktive_rsvmitglieder
from mvd.mvd.utils.nextcloud import NCSettings, handle_rsvmitglied_folder
try:
    from jinja2 import pass_context as context_decorator
except ImportError:
    from jinja2 import contextfunction as context_decorator
from jinja2.runtime import Context

class RSVMitglied(Document):
    def autoname(self):
        if self.mv_mitgliedschaft:
            vorname = self.vorname if self.vorname else frappe.db.get_value("Mitgliedschaft", self.mv_mitgliedschaft, "vorname_1")
            nachname = self.nachname if self.nachname else frappe.db.get_value("Mitgliedschaft", self.mv_mitgliedschaft, "nachname_1")
            mitgl_nr = self.mitglied_nr if self.mitglied_nr else frappe.db.get_value("Mitgliedschaft", self.mv_mitgliedschaft, "mitglied_nr")
        elif self.faktura_kunde:
            vorname = frappe.db.get_value("Kunden", self.faktura_kunde, "vorname")
            nachname = frappe.db.get_value("Kunden", self.faktura_kunde, "nachname")
            mitgl_nr = self.faktura_kunde
        
        new_name = "{0}_{1}_{2}_{3}".format(nachname, vorname, mitgl_nr, formatdate(today(), "dd.MM.yy"))

        if frappe.db.exists("RSVMitglied", new_name):
            counter = frappe.db.sql(
                """
                    SELECT COUNT(`name`) AS `qty` FROM `tabRSVMitglied` WHERE `name` LIKE '{0}%'
                """.format(new_name),
                as_dict=True
            )[0].qty

            new_name = "{0}-{1}".format(new_name, counter)
        
        self.name = new_name
    
    def before_save(self):
        if self.faktura_kunde:
            self.faktura_kunde_name = "{0} {1}".format(frappe.db.get_value("Kunden", self.faktura_kunde, "vorname"), frappe.db.get_value("Kunden", self.faktura_kunde, "nachname"))
        else:
            self.faktura_kunde_name = None

        if self.rsvmandat:
            self.fetch_rsv_mandat_themen()
        
        self.fetch_document_table()
        self.sync_dokumente_mit_anhaengen()

        if self.status == 'Geprüft':
            self.datum_pruefung = today()

        if self.status == 'Abgeschlossen':
            self.abschluss_datum = today()
        else:
            self.abschluss_datum = None

        if self.status == 'Abgelehnt':
            self.abgelehnt_datum = today()
        else:
            self.abgelehnt_datum = None
    
    def after_insert(self):
        if not self.bfs_nr or not self.adr_egaid:
            gebaeudeverzeichnis_id_and_bfs_nr = get_gebaeudeverzeichnis_id(hausnummer=self.hausnummer, nr_zusatz=self.nr_zusatz, strasse=self.strasse, plz=self.plz, ort=self.ort)
            if gebaeudeverzeichnis_id_and_bfs_nr is not None:
                self.adr_egaid = gebaeudeverzeichnis_id_and_bfs_nr.get("adr_egaid")
                self.bfs_nr = gebaeudeverzeichnis_id_and_bfs_nr.get("bfs_nr")
        
        self.save()
    
    def on_update(self):
        self.delete_removed_attachments()
        handle_rsvmitglied_folder(self)
        if self.rsvmandat:
            args = {
                'rsvmitglied': self.name,
                'rsvmandat': self.rsvmandat
            }
            enqueue("mvd.mvd.doctype.rsvmandat.rsvmandat.update_rsvmandat", queue='short', job_name='Update {0}'.format(self.rsvmandat), timeout=5000, enqueue_after_commit=True, **args)
        if self.mv_mitgliedschaft:
            args = {
                'mitglied': self.mv_mitgliedschaft
            }
            enqueue("mvd.mvd.doctype.siedlungsfall.siedlungsfall.update_mitglied_in_siedlungsfall", queue='short', job_name='Update {0} in Siedlungsfall'.format(self.mv_mitgliedschaft), timeout=5000, **args)

    def fetch_rsv_mandat_themen(self):
        rsvmandat = frappe.get_doc("RSVMandat", self.rsvmandat)
        already_added_themen = []
        self.thema = []

        for thema in rsvmandat.thema:
            if thema.thema and thema.thema not in already_added_themen:
                self.append("thema", {'thema': thema.thema})
                already_added_themen.append(thema.thema)
    
    def fetch_document_table(self):
        fetched_documents = []
        if len(self.dokumente) > 0:
            for document in self.dokumente:
                fetched_documents.append(document.dokument)
        
        for _thema in self.thema:
            thema = frappe.get_doc("Beratungskategorie", _thema.thema)
            for document in thema.dokumente:
                if document.dokument not in fetched_documents:
                    fetched_documents.append(document.dokument)
                    doc_row = self.append("dokumente", {})
                    doc_row.dokument = document.dokument
                    if document.dokument == 'Mietvertrag':
                        mietvertrag_pfad = self.get_mietvertrag_pfad()
                        if mietvertrag_pfad:
                            doc_row.file_upload = mietvertrag_pfad
                    # if document.dokument == 'Schadenanzeige':
                    #     attachments = frappe.db.sql(
                    #         """
                    #             SELECT `file_url`, `file_name`
                    #             FROM `tabFile`
                    #             WHERE `attached_to_doctype` = 'RSVMitglied'
                    #             AND `attached_to_name` = '{0}'
                    #             LIMIT 1
                    #         """.format(self.name),
                    #         as_dict=True
                    #     )
                    #     if len(attachments) > 0:
                    #         for attachment in attachments:
                    #             if "Schadenanzeige" in attachment.file_name and "{0}".format(self.name) in attachment.file_name:
                    #                 doc_row.file_upload = attachment.file_url
    
    def get_own_attachments(self):
        """Anhänge dieses RSVMitglieds ohne die generierten ZIP-Files."""
        if self.is_new():
            return []
        files = frappe.get_all("File",
            filters={"attached_to_doctype": "RSVMitglied", "attached_to_name": self.name, "is_folder": 0},
            fields=["name", "file_name", "file_url"], order_by="creation asc")
        return [f for f in files if f.file_url and not self.is_rsv_zip(f)]

    def is_rsv_zip(self, file):
        if file.file_url in (self.zip_file, self.zip_file_verschluesselt):
            return True
        file_name = file.file_name or ""
        return file_name.endswith(".zip") and file_name.startswith(("Dokumente_", "Anlagen_"))

    def sync_dokumente_mit_anhaengen(self):
        """
        Hält die Tabelle 'dokumente' und die Anhänge synchron:
        - Datei aus Zeile entfernt/ersetzt oder Zeile gelöscht -> eigener Anhang
          wird in on_update gelöscht
        - Anhang ohne Zeile (z.B. via Seitenleiste) -> neue Zeile 'Weiteres Dokument'
        - Zeile verweist auf nicht (mehr) existierende Datei -> Hinweis
        Der Abgleich passiert beim Speichern, weil Frappe v12 bei Uploads aus einer
        Tabellenzeile kein attached_to_field mitgibt.
        """
        own_urls = set(f.file_url for f in self.get_own_attachments())
        current_urls = set(row.file_upload for row in self.dokumente if row.file_upload)

        old_doc = self.get_doc_before_save()
        removed_urls = set()
        if old_doc:
            old_urls = set(row.file_upload for row in old_doc.dokumente if row.file_upload)
            # Nur eigene Anhänge löschen, nie z.B. den Mietvertrag der Beratung
            removed_urls = (old_urls - current_urls) & own_urls
        self.flags.rsv_files_to_delete = list(removed_urls)

        for file_url in sorted(own_urls - current_urls - removed_urls):
            self.append("dokumente", {"dokument": "Weiteres Dokument", "file_upload": file_url})

        broken = []
        for row in self.dokumente:
            if row.file_upload and not frappe.db.exists("File", {"file_url": row.file_upload}):
                broken.append("Zeile {0} «{1}»".format(row.idx, escape(row.dokument or "")))
        if broken:
            frappe.msgprint(
                "Die verlinkte Datei existiert nicht mehr:<ul>{0}</ul>"
                "Bitte die Datei in der jeweiligen Zeile neu hochladen bzw. korrekt verlinken.".format(
                    "".join("<li>{0}</li>".format(b) for b in broken)),
                title="Dokumente prüfen", indicator="orange")

    def delete_removed_attachments(self):
        for file_url in self.flags.rsv_files_to_delete or []:
            for f in frappe.get_all("File", filters={"attached_to_doctype": "RSVMitglied",
                    "attached_to_name": self.name, "file_url": file_url}, fields=["name"]):
                try:
                    frappe.delete_doc("File", f.name, ignore_permissions=True)
                except Exception:
                    frappe.log_error(frappe.get_traceback(), "RSVMitglied: Anhang löschen")
        self.flags.rsv_files_to_delete = []

    def get_mietvertrag_pfad(self):
        mietvertrag_pfad = frappe.db.sql(
            """
                SELECT `bd`.`file` AS `mietvertrag_pfad`
                FROM `tabBeratung` AS `b`
                LEFT JOIN `tabBeratungsdateien` AS `bd` ON `b`.`name` = `bd`.`parent`
                WHERE `b`.`rsv_mitglied` = '{0}'
                AND `bd`.`document_type` = 'Mietvertrag'
            """.format(self.name),
            as_dict=True
        )
        if len(mietvertrag_pfad) < 1: return None

        return mietvertrag_pfad[0].mietvertrag_pfad
    
    def get_gruppenmandat(self, force_new_rsvmandat=0, for_lookup=False):
        siedlung = get_siedlung(self.adr_egaid)
        if siedlung:
            rsvmandat = get_gruppenmandat_based_on_siedlung(siedlung, force_new_rsvmandat=force_new_rsvmandat, for_lookup=for_lookup)
            if for_lookup:
                return rsvmandat
            if rsvmandat.get("qty") in [0, 1]:
                return rsvmandat.get("rsvmandat")
        
        return None
    
    def create_zip(self):
        # Ohne Parameter: wird vom Formular via runserverobj aufgerufen.
        return self._create_zip_from_documents(self.collect_zip_documents())

    def _create_zip_from_documents(self, documents):
        if documents:
            file_url = create_zip_and_attach(
                documents=documents,
                doctype=self.doctype,
                docname=self.name,
                zip_name="Dokumente_{0}.zip".format(self.name)
            )
            self.db_set("zip_file", file_url)
            return file_url

    def collect_zip_documents(self):
        """
        Liest alle Dokumente mit Datei einmal ein (#2280). Kann eine Datei nicht
        gelesen werden, wird kein ZIP erstellt, damit nie ein unvollständiges ZIP
        (z.B. ohne Schadenanzeige) an die Coop geht. Zeilen ohne Datei werden
        wie bisher übersprungen.
        """
        documents = []
        used_names = set()
        errors = []
        for row in self.dokumente:
            if not row.file_upload:
                continue
            try:
                file_name, content, fehler = get_rsv_file_content(row.file_upload, self)
            except Exception:
                frappe.log_error(frappe.get_traceback(), "RSVMitglied: ZIP Creation")
                fehler = "Die Datei konnte nicht gelesen werden"
            if fehler:
                frappe.log_error(
                    "RSVMitglied: {0}\nZeile {1} ({2}): {3}\nfile_upload: {4}".format(
                        self.name, row.idx, row.dokument, fehler, row.file_upload),
                    "RSVMitglied: ZIP Creation"
                )
                errors.append("Zeile {0} «{1}»: {2}".format(
                    row.idx, escape(row.dokument or ""), escape(fehler)))
                continue
            documents.append((unique_zip_name(file_name, used_names), content))

        if errors:
            frappe.throw(
                "Folgende Dokumente konnten nicht gelesen werden:<ul>{0}</ul>"
                "Bitte die Datei in der jeweiligen Zeile neu hochladen bzw. korrekt verlinken.".format(
                    "".join("<li>{0}</li>".format(e) for e in errors)),
                title="ZIP-File kann nicht erstellt werden"
            )
        return documents
    
    def open_beratung(self):
        beratung = frappe.db.sql(
            """
                SELECT `name` FROM `tabBeratung`
                WHERE `rsv_mitglied` = '{0}'
            """.format(self.name),
            as_dict=True
        )

        if len(beratung) < 1:
            frappe.throw("Es wurde keine zugehörige Beratung gefunden.")
        
        return beratung[0].name
    
    def get_or_create_rsv_mandat(self, force_new_rsvmandat=0, for_lookup=False):
        return self.get_gruppenmandat(force_new_rsvmandat=force_new_rsvmandat, for_lookup=for_lookup)

    def get_download_token(self):
        # Token für den Login-Link in der Coop-Mail
        # Bleibt pro RSVMitglied gleich, damit bereits verschickte Links gültig bleiben.
        if not self.download_token:
            self.db_set("download_token", frappe.generate_hash(length=32))
        return self.download_token

    def get_rsvmitglied_zip_attachment(self):
        """
        Sammelt alle im Feld 'dokumente' hinterlegten Dateien des Mitglieds, 
        verpackt sie in ein passwortgeschütztes ZIP-Archiv und generiert einen 
        unerratbaren Dateinamen.
        """
        # Passwort aus der Sektion laden. Fehlt es, abbrechen - sonst landet ein
        # veralteter Link aus einem früheren Lauf in der Coop-Mail (#2280).
        sektion_id = frappe.db.get_value("RSVMandat", self.rsvmandat, "sektion_id")
        zip_password = None
        if sektion_id:
            zip_password = get_decrypted_password("Sektion", sektion_id, "mandat_zip_passwort", raise_exception=False)
        if not zip_password:
            frappe.throw("Kein ZIP-Passwort in der Sektion {0} hinterlegt.".format(sektion_id or ""))

        # Beide ZIPs aus denselben, einmal gelesenen Inhalten erstellen
        documents = self.collect_zip_documents()
        self._create_zip_from_documents(documents)

        if not documents:
            return None

        # ZIP-Erstellung mit AES-Verschlüsselung
        zip_buffer = io.BytesIO()
        with pyzipper.AESZipFile(zip_buffer, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as zip_file:
            zip_file.setpassword(zip_password.encode('utf-8'))
            for file_name, content in documents:
                zip_file.writestr(file_name, content)

        random_hash = frappe.generate_hash(length=32)
        encrypted_filename = "Anlagen_{0}.zip".format(random_hash)
        enc_file_path = frappe.get_site_path("public", "files", encrypted_filename)
        with open(enc_file_path, "wb") as f:
            f.write(zip_buffer.getvalue())

        enc_file_doc = frappe.get_doc({
            "doctype": "File",
            "file_name": encrypted_filename,
            "file_url": "/files/{0}".format(encrypted_filename),
            "is_private": 0,
            "attached_to_doctype": self.doctype,
            "attached_to_name": self.name
        })
        # Öffentlicher Versandlink muss weiterhin ohne Nextcloud-Login funktionieren.
        enc_file_doc.flags.keep_local_for_rsv_zip = True
        enc_file_doc.insert(ignore_permissions=True)
        frappe.db.commit()

        self.db_set("zip_file_verschluesselt", enc_file_doc.file_url)

        return {
            "fname": encrypted_filename,
            "fcontent": zip_buffer.getvalue()
        }
    
def get_rsv_file_content(file_url, rsvmitglied):
    """
    Lokale Dokumente und Nextcloud-Dateien für beide ZIP-Varianten lesen.
    Rückgabe: (file_name, content, fehler) - fehler ist None oder ein für
    Benutzer:innen verständlicher Grund (ohne frappe.throw, damit der Aufrufer
    alle Zeilen sammeln und gemeinsam melden kann).
    """
    if file_url.startswith(('https://', 'http://')):
        ncs = NCSettings(rsvmitglied.get('sektion_id'))
        if not ncs.IS_ENABLED:
            return None, None, "Nextcloud ist für diese Sektion nicht aktiviert"
        parsed = urlparse(file_url)
        origin = urlparse(ncs.BASE_ORIGIN or "")
        file_id = parsed.path.rstrip('/').split('/')[-1]
        if (parsed.scheme, parsed.netloc) != (origin.scheme, origin.netloc) or not file_id.isdigit():
            return None, None, "Der Link verweist nicht auf eine gültige Nextcloud-Datei"
        try:
            remote_path = ncs.get_nextcloud_remote_path(file_id)
            if not remote_path:
                return None, None, "Die Datei existiert auf der Nextcloud nicht mehr (verschoben oder gelöscht?)"
            return os.path.basename(remote_path), ncs.download_file(remote_path), None
        except requests.RequestException:
            frappe.log_error(frappe.get_traceback(), "RSVMitglied: ZIP Creation")
            return None, None, "Die Nextcloud ist nicht erreichbar, bitte später erneut versuchen"
    file_path = resolve_file_path(file_url)
    if not file_path or not os.path.isfile(file_path):
        return None, None, "Die Datei wurde auf dem Server nicht gefunden"
    with open(file_path, 'rb') as content:
        return os.path.basename(file_path), content.read(), None


def sync_dokumente_nach_anhang_geloescht(file, event):
    """
    File.after_delete: Anhang eines RSVMitglieds wurde gelöscht (z.B. Seitenleiste).
    Zeilen 'Weiteres Dokument' werden entfernt, benötigte Dokumente bleiben als
    leere Zeile bestehen. Direkt per SQL, um on_update (Ordner, Enqueue) nicht auszulösen.
    """
    if file.attached_to_doctype != "RSVMitglied" or not file.attached_to_name or not file.file_url:
        return
    rows = frappe.db.sql("""
        SELECT `name`, `dokument` FROM `tabRSV Mandat Dokumente`
        WHERE `parenttype` = 'RSVMitglied' AND `parentfield` = 'dokumente'
        AND `parent` = %s AND `file_upload` = %s
    """, (file.attached_to_name, file.file_url), as_dict=True)
    if not rows:
        return
    for row in rows:
        if row.dokument == "Weiteres Dokument":
            frappe.db.sql("DELETE FROM `tabRSV Mandat Dokumente` WHERE `name` = %s", row.name)
        else:
            frappe.db.sql("""
                UPDATE `tabRSV Mandat Dokumente`
                SET `file_upload` = NULL, `formal_gepr` = 0, `inhalt_gepr` = 0
                WHERE `name` = %s
            """, row.name)
    # Reihenfolge (idx) nach dem Löschen lückenlos halten
    for idx, row in enumerate(frappe.db.sql("""
            SELECT `name` FROM `tabRSV Mandat Dokumente`
            WHERE `parenttype` = 'RSVMitglied' AND `parentfield` = 'dokumente' AND `parent` = %s
            ORDER BY `idx`""", file.attached_to_name, as_dict=True), 1):
        frappe.db.sql("UPDATE `tabRSV Mandat Dokumente` SET `idx` = %s WHERE `name` = %s", (idx, row.name))
    frappe.db.set_value("RSVMitglied", file.attached_to_name, "modified", now(), update_modified=False)
    frappe.get_doc("RSVMitglied", file.attached_to_name).add_comment("Comment",
        "Anhang {0} wurde gelöscht, Dokument-Zeile(n) {1} angepasst.".format(
            escape(file.file_name or file.file_url),
            ", ".join("«{0}»".format(escape(r.dokument or "")) for r in rows)))


def unique_zip_name(file_name, used_names):
    """Gleiche Dateinamen würden sich im ZIP überschreiben -> 'name (2).pdf'."""
    base, ext = os.path.splitext(file_name)
    candidate, n = file_name, 1
    while candidate.lower() in used_names:
        n += 1
        candidate = "{0} ({1}){2}".format(base, n, ext)
    used_names.add(candidate.lower())
    return candidate


def resolve_file_path(file_url):
    file_url = unquote(file_url)

    if file_url.startswith("/private/files/"):
        filename = file_url.replace("/private/files/", "", 1)
        return frappe.get_site_path("private", "files", filename)

    if file_url.startswith("/files/"):
        filename = file_url.replace("/files/", "", 1)
        return frappe.get_site_path("public", "files", filename)

    return None


def create_zip_and_attach(documents, doctype, docname, zip_name="documents.zip"):
    """documents: Liste (file_name, content) aus RSVMitglied.collect_zip_documents."""
    zip_path = frappe.get_site_path("private", "files", zip_name)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for file_name, content in documents:
            zipf.writestr(file_name, content)

    file_doc = frappe.get_doc({
        "doctype": "File",
        "file_name": zip_name,
        "file_url": "/private/files/{0}".format(zip_name),
        "is_private": 1,
        "attached_to_doctype": doctype,
        "attached_to_name": docname
    })

    file_doc.flags.keep_local_for_rsv_zip = True
    file_doc.insert(ignore_permissions=True)
    frappe.db.commit()

    return file_doc.file_url

def get_gebaeudeverzeichnis_id(hausnummer=None, nr_zusatz=None, strasse=None, plz=None, ort=None):
    full_number = "{0}{1}".format(hausnummer or "", nr_zusatz or "")
    safe_strasse = str(strasse).replace("'", "''")
    safe_ort = str(ort).replace("'", "''")
    safe_full_number = str(full_number).replace("'", "''")
    sql_result = frappe.db.sql("""SELECT `name`, `com_fosnr`
                        FROM `tabAmtliches Gebaeudeverzeichnis`
                        WHERE `plz` = '{0}'
                        AND `stn_label` = '{1}'
                        AND `adr_number` = '{2}'
                        AND `wohnort` = '{3}'
                        LIMIT 1
                        """.format(plz or '', safe_strasse, safe_full_number, safe_ort), as_dict=True)
    if len(sql_result) > 0:
        return {
            'adr_egaid': sql_result[0].name,
            'bfs_nr': sql_result[0].com_fosnr
        }
    
    return None

def get_siedlung(adr_egaid, no_auto_creation=False):
    def create_siedlung(adr_egaid):
        new_siedlung = frappe.new_doc('Siedlung')

        gebaeudeverzeichnis_row = new_siedlung.append('zugehoerige_gebaeude', {})
        gebaeudeverzeichnis_row.adr_egaid = adr_egaid

        new_siedlung.insert()
        return new_siedlung.name
    
    query = """
        SELECT `parent`
        FROM `tabZugehoerige Gebaeude`
        WHERE `adr_egaid` = '{0}'
    """.format(adr_egaid)

    siedlung = frappe.db.sql(query, as_dict=True)
    if len(siedlung) > 0:
        return siedlung[0].parent
    
    if no_auto_creation:
        return None
    
    return create_siedlung(adr_egaid)

def get_gruppenmandat_based_on_siedlung(siedlung, force_new_rsvmandat=0, for_lookup=False):
    def create_gruppenmandat_based_on_siedlung(siedlung):
        new_rsvmandat = frappe.new_doc('RSVMandat')
        new_rsvmandat.siedlung = siedlung
        new_rsvmandat.insert()
        return new_rsvmandat.name
    
    if force_new_rsvmandat == 1:
        return {
            'qty': 0,
            'rsvmandat': create_gruppenmandat_based_on_siedlung(siedlung)
        }
    
    query = """
        SELECT `name`
        FROM `tabRSVMandat`
        WHERE `siedlung` = '{0}'
    """.format(siedlung)

    rsvmandat = frappe.db.sql(query, as_dict=True)
    if len(rsvmandat) < 1:
        if for_lookup:
            return {
                'qty': 0
            }
        return {
            'qty': 0,
            'rsvmandat': create_gruppenmandat_based_on_siedlung(siedlung)
        }
    else:
        return {
            'qty': len(rsvmandat),
            'rsvmandat': rsvmandat[0].name if len(rsvmandat) == 1 else rsvmandat
        }

@frappe.whitelist()
def check_for_existing_rsvmandat(**kwargs):
    rsvmandat = None
    gebaeudeverzeichnis_id_and_bfs_nr = get_gebaeudeverzeichnis_id(hausnummer=kwargs.get("hausnummer", None), nr_zusatz=kwargs.get("nr_zusatz", None), strasse=kwargs.get("strasse", None), plz=kwargs.get("plz", None), ort=kwargs.get("ort", None))
    if gebaeudeverzeichnis_id_and_bfs_nr is not None:
        adr_egaid = gebaeudeverzeichnis_id_and_bfs_nr.get("adr_egaid")
        siedlung = get_siedlung(adr_egaid, no_auto_creation=True)
        if siedlung:
            rsvmandat = get_gruppenmandat_based_on_siedlung(siedlung)
    
    if rsvmandat:
        return siedlung
    
    return rsvmandat

@frappe.whitelist()
def create_rsv_mitglied(**kwargs):
    rsv_mitglied = frappe.new_doc("RSVMitglied")
    rsv_mitglied.strasse = kwargs.get("strasse", None)
    rsv_mitglied.hausnummer = kwargs.get("hausnummer", None)
    rsv_mitglied.nr_zusatz = kwargs.get("nr_zusatz", None)
    rsv_mitglied.plz = kwargs.get("plz", None)
    rsv_mitglied.ort = kwargs.get("ort", None)
    rsv_mitglied.mv_mitgliedschaft = kwargs.get("mv_mitgliedschaft", None)
    rsv_mitglied.faktura_kunde = kwargs.get("faktura_kunde", None)
    
    if kwargs.get("mandat_typ", None):
        rsv_mitglied.status = kwargs.get("mandat_typ", None)

    rsv_mitglied.insert()
    return rsv_mitglied.name

### Jinja-Methoden für die RSV-Mandat E-Mails ###
@context_decorator
def rsv_dokumente_fehlende(ctx):
    doc = get_doc_from_ctx(ctx)
    if doc.get("doctype") == "RSVMitglied":
        if doc.dokumente:
            document_list_html = ""
            for document in doc.dokumente:
                if cint(document.formal_gepr) != 1:
                    document_list_html += "- {0}<br>".format(document.dokument)
            return document_list_html
    
    return '---'

@context_decorator
def rsv_dokumente_erhalten(ctx):
    doc = get_doc_from_ctx(ctx)
    if doc.get("doctype") == "RSVMitglied":
        if doc.dokumente:
            document_list_html = ""
            for document in doc.dokumente:
                if cint(document.formal_gepr) == 1:
                    document_list_html += "- {0}<br>".format(document.dokument)
            return document_list_html
    
    return '---'

@frappe.whitelist()
def get_siedlungs_adressen_html(adr_egaid):
    adr = frappe.get_doc("Amtliches Gebaeudeverzeichnis", adr_egaid)
    data = {
        'adr_egaid': adr_egaid,
        'strasse': adr.stn_label,
        'nummer': adr.adr_number,
        'plz': adr.plz,
        'ort': adr.wohnort
    }
    return frappe.render_template('templates/includes/siedlungsadresse.html', data)

# ---------------------------------------------------------------------------
# (Hilfs-) Methoden für die HTML Darstellung der Informationen aus RSV-Mandat
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_rsv_mandat_html(rsv_mandat):
    fieldlist = [
        'typ',
        'bezeichnung',
        'siedlung',
        'schlichtungsbehoerde',
        'vermieterin',
        'verwaltung',
        {
            'fieldname': 'thema',
            'value_field': 'thema'
        },
        {
            'fieldname': 'sprachen',
            'value_field': 'sprache'
        },
        'publikation_per',
        'frist',
        'verhandlungsdatum',
        'fallnummer',
        'kurzbeschrieb',
        'notizen'
    ]
    
    return get_field_values_html("RSVMandat", rsv_mandat, fieldlist)

def get_field_values_html(doctype, docname, fieldlist):
    """
    Erstellt eine HTML-Darstellung ausgewählter Felder eines Frappe-Dokuments.

    fieldlist Beispiele:

        [
            "first_name",
            "last_name",
            "email"
        ]

    oder gemischt:

        [
            "first_name",
            "last_name",
            {
                "fieldname": "languages",
                "value_field": "language"
            },
            {
                "fieldname": "customer_group",
                "label": "Kundengruppe"
            }
        ]

    Unterstützt u.a.:
    - Data
    - Link
    - Select
    - Date
    - Datetime
    - Currency
    - Float
    - Int
    - Check
    - Text / Small Text / Long Text
    - Table MultiSelect
    """

    doc = frappe.get_doc(doctype, docname)
    meta = frappe.get_meta(doctype)

    rows = []

    for field_config in fieldlist:
        config = normalize_field_config(field_config)

        fieldname = config["fieldname"]
        df = meta.get_field(fieldname)

        if not df:
            continue

        label = config.get("label") or df.label or fieldname

        value = get_field_value_html(
            doc=doc,
            df=df,
            config=config
        )

        if not value:
            continue

        rows.append(
            """
            <div style="
                display: flex;
                padding: 6px 0;
                border-bottom: 1px solid #e5e5e5;
            ">
                <div style="
                    width: 35%;
                    font-weight: 600;
                    padding-right: 15px;
                    box-sizing: border-box;
                ">
                    {label}
                </div>
                <div style="
                    width: 65%;
                    box-sizing: border-box;
                ">
                    {value}
                </div>
            </div>
            """.format(
                label=escape(str(label)),
                value=value
            )
        )

    return """
        <div style="
            width: 100%;
            font-size: 13px;
            line-height: 1.4;
        ">
            {rows}
        </div>
    """.format(
        rows="".join(rows)
    )


def normalize_field_config(field_config):
    # Vereinheitlichung der field_config aka field_list

    if isinstance(field_config, str):
        return {
            "fieldname": field_config
        }

    if isinstance(field_config, dict):
        if not field_config.get("fieldname"):
            frappe.throw("fieldname fehlt in fieldlist-Konfiguration.")

        return field_config

    frappe.throw(
        "Ungültiger Eintrag in fieldlist: {0}".format(field_config)
    )


def get_field_value_html(doc, df, config):
    if df.fieldtype == "Table MultiSelect":
        return get_table_multiselect_html(
            doc=doc,
            df=df,
            config=config
        )

    value = doc.get(df.fieldname)

    if value is None or value == "":
        return False

    if df.fieldtype == "Check":
        return "Ja" if value else "Nein"

    if df.fieldtype in (
        "Text",
        "Small Text",
        "Long Text",
        "Text Editor"
    ):
        return escape(str(value)).replace("\n", "<br>")

    return format_standard_value(
        value=value,
        df=df,
        doc=doc
    )


def format_standard_value(value, df, doc):
    try:
        formatted_value = frappe.format_value(
            value,
            df=df,
            doc=doc
        )
    except Exception:
        formatted_value = value

    if formatted_value is None or formatted_value == "":
        return "-"

    return escape(str(formatted_value))


def get_table_multiselect_html(doc, df, config):
    """
    Formatiert ein Table MultiSelect Feld.

    value_field kann explizit angegeben werden:

        {
            "fieldname": "languages",
            "value_field": "language"
        }

    Falls value_field nicht angegeben wird, wird versucht,
    automatisch das passende Feld im Child-Doctype zu finden.
    """

    child_rows = doc.get(df.fieldname) or []

    if not child_rows:
        return False

    value_fieldname = config.get("value_field")

    child_meta = frappe.get_meta(df.options)

    if not value_fieldname:
        value_fieldname = find_table_multiselect_value_field(child_meta)

    if not value_fieldname:
        return "-"

    child_df = child_meta.get_field(value_fieldname)

    values = []

    for row in child_rows:
        value = row.get(value_fieldname)

        if value is None or value == "":
            continue

        if child_df:
            formatted_value = format_standard_value(
                value=value,
                df=child_df,
                doc=row
            )
        else:
            formatted_value = escape(str(value))

        values.append(formatted_value)

    if not values:
        return "-"

    separator = config.get("separator", ", ")

    return escape(separator).join(values)


def find_table_multiselect_value_field(child_meta):
    """
    Versucht automatisch, das relevante Feld eines Table MultiSelect
    Child-Doctypes zu finden.

    Priorität:
    1. Link
    2. Data
    3. Select
    """

    for fieldtype in ("Link", "Data", "Select"):
        for df in child_meta.fields:
            if df.fieldtype == fieldtype:
                return df.fieldname

    return None

@frappe.whitelist()
def get_coop_email_data(docname):
    doc = frappe.get_doc("RSVMitglied", docname)
    
    if not doc.rsvmandat:
        frappe.throw("Kein RSV-Mandat verknüpft.")
        
    rsvmandat = frappe.get_doc("RSVMandat", doc.rsvmandat)
    
    sektion_data = frappe.db.get_value("Sektion", "MVZH", 
        ["template_bestaetigung_rsv", 
         "rsv_email_absender",
         "e_mail_rsv"], as_dict=True)

    va_email = ""
    if rsvmandat.anwalt:
        va_users = frappe.db.get_all("Termin Kontaktperson Multi User", 
                                     filters={"parent": rsvmandat.anwalt}, 
                                     fields=["user"])
        if va_users:
            va_email = va_users[0]["user"]

    absender_format = "{0} <{1}>".format(
        "mv Zürich", 
        sektion_data.get("rsv_email_absender")
    )

    template_bestaetigung_rsv_name = sektion_data.get("template_bestaetigung_rsv")
    e_mail_rsv = sektion_data.get("e_mail_rsv")

    if not e_mail_rsv:
        frappe.throw("Keine Empfänger für die Rechtsschutzversicherung gefunden.")
    if not template_bestaetigung_rsv_name:
        frappe.throw("Kein Template für RSV Bestätigung hinterlegt.")

    # Zusatzzeile für KGM & GGM: vorerst weggelassen (#2322) – zählt auch Mitglieder,
    # die sich nie mehr gemeldet haben, und verwirrt darum die VAs
    anzahl_info_html = ""
    # if rsvmandat.typ in ('KGM', 'GGM'):
    #     anzahl_mitglieder = count_aktive_rsvmitglieder(doc.rsvmandat)
    #     anzahl_info_html = "<br><p><strong>Anzahl RSV-Mitglieder im Mandat:</strong> {0}</p>".format(anzahl_mitglieder)
        
    template_bestaetigung_rsv = get_email_template(template_bestaetigung_rsv_name, {"doc": doc})
    
    doc.get_rsvmitglied_zip_attachment()

    # Zwei Download-Links: verschluesseltes ZIP (oeffentlich, Passwort aus Sektion)
    # und unverschluesseltes ZIP ueber den Portal-Endpunkt (Session und VA-Zuordnung)
    zip_links = []
    if doc.zip_file_verschluesselt:
        zip_links.append(
            '<a href="{0}">Download der Anlagen als ZIP (verschlüsselt)</a>'
            ' – für die Coop Rechtsschutzversicherung'.format(
                get_url(doc.zip_file_verschluesselt)
            )
        )
    if doc.zip_file:
        zip_links.append(
            '<a href="{0}">Download der Anlagen als ZIP (Login)</a>'
            ' – für Vertrauensanwält:innen (Achtung: Man muss bereits im Libracore eingeloggt sein)'.format(
                get_url("/api/method/mvd.www.va.meine_mandate.download_zip?token={0}".format(doc.get_download_token()))
            )
        )

    zip_link_html = ""
    if zip_links:
        zip_link_html = "<br><br>" + "<br>".join(zip_links)

    full_message = template_bestaetigung_rsv.get("message") + anzahl_info_html + zip_link_html
    
    return {
        "recipients": e_mail_rsv,
        "cc": va_email,
        "sender": absender_format,
        "subject": template_bestaetigung_rsv.get("subject"),
        "content": full_message
    }

@frappe.whitelist()
def send_coop_email_custom(docname, recipients, cc, subject, content):
    doc = frappe.get_doc("RSVMitglied", docname)
    
    sektion_data = frappe.db.get_value("Sektion", "MVZH", "rsv_email_absender", as_dict=True)
    rsv_email_absender = sektion_data.get("rsv_email_absender")
    
    # Fallback auf aktuellen User, falls Absender nicht gesetzt
    if rsv_email_absender:
        absender_format = "mv Zürich <{0}>".format(rsv_email_absender)
    else:
        absender_format = frappe.session.user

    cc_list = [cc] if cc else []
    
    comm = make(
        recipients=[recipients],
        sender=absender_format,
        subject=subject,
        content=content,
        doctype="RSVMitglied",
        name=docname,
        send_email=False
    )["name"]
    
    frappe.sendmail(
        recipients=[recipients],
        sender=absender_format,
        cc=cc_list,
        subject=subject,
        content=content,
        reference_doctype="RSVMitglied",
        reference_name=docname,
        communication=comm,
        message_id=frappe.get_value("Communication", comm, "message_id"),
        now=True
    )
    set_coop_email_gesendet(doc)
    
    return True

@frappe.whitelist()
def mark_coop_email_sent(docname):
    """
    Wird vom Formular aufgerufen, nachdem die E-Mail an die Coop ueber den
    MailComposer erfolgreich verschickt wurde (#2151).
    """
    doc = frappe.get_doc("RSVMitglied", docname)
    doc.check_permission("write")
    set_coop_email_gesendet(doc)
    return True

def set_coop_email_gesendet(doc):
    # Erst nach dem tatsaechlichen Versand setzen - nicht schon beim Vorbereiten
    # der E-Mail, sonst sieht ein abgebrochener Versand wie gesendet aus (#2151).
    doc.db_set({
        "sendung_an_coop": now(),
        "status": "Eingereicht"
    })
