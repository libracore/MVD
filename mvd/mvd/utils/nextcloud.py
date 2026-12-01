# -*- coding: utf-8 -*-
# Copyright (c) 2025, libracore AG and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.utils.file_manager import save_file
from frappe.utils.password import get_decrypted_password
from frappe.utils import cint, escape_html
import urllib.parse as urlparse
import requests
import posixpath
import mimetypes
import xml.etree.ElementTree as ET
import uuid
import jwt
import json

# ---------------------------------------------
# ---------- NextCloud Klassenobjekt ----------
# ---------------------------------------------
class NCSettings():
    def __init__(self, sektion=None):
        '''
        Alle Einstellungen inkl. Hilfsmethoden rundum die Nextcloud Anbindung als Klassenobjekt
        '''
        if not sektion:
            self.IS_ENABLED = False
            return
        
        mvd_settings                  = frappe.get_doc("MVD Settings", "MVD Settings")
        sektion_settings              = frappe.get_doc("Sektion", sektion)
        self.IS_ENABLED               = True if cint(sektion_settings.nc_enabled) == 1 else False

        if not self.IS_ENABLED: return

        self.BASE_SEKTION             = sektion_settings.nc_base_folder or sektion_settings.name
        self.BASE_MITGLIED            = "{0}/{1}".format(self.BASE_SEKTION, sektion_settings.nc_mitglied_base_folder or "Mitglieder")
        self.MITGLIED_BERATUNG_FOLDER = sektion_settings.nc_mitglied_beratung_base_folder or "Beratungen"
        self.BASE_BERATUNG            = "{0}/{1}".format(self.BASE_SEKTION, sektion_settings.nc_beratung_base_folder or "Beratungen")
        self.BASE_INTERESSENT         = "{0}/{1}".format(self.BASE_SEKTION, sektion_settings.nc_interessenten_base_folder or "Interessenten")

        self.BASE_ORIGIN              = mvd_settings.nc_host
        self.USERNAME                 = mvd_settings.nc_user
        self.WEBDAV_BASE              = "{0}/remote.php/dav/files/{1}".format(self.BASE_ORIGIN, urlparse.quote(self.USERNAME))
        self.APP_PASS                 = get_decrypted_password("MVD Settings", "MVD Settings", 'nc_password', False)
        self.VERIFY_TLS               = True if cint(mvd_settings.nc_verify_ssl) else False

        self.DAV_NS                   = {
                                          "d": "DAV:",
                                          "oc": "http://owncloud.org/ns",
                                          "nc": "http://nextcloud.org/ns",
                                      }

    def get_mitglied_group(self, mitglied_nr):
        """
        Ermittelt den Gruppenordner anhand der ersten 7 Zeichen der Mitgliednummer
        Beispiel:
            MV03712836 -> MV03712
        """
        if not mitglied_nr:
            return None

        mitglied_nr = str(mitglied_nr).strip()

        if not mitglied_nr or mitglied_nr == "MV":
            return None

        return mitglied_nr[:7]


    def get_mitglied_path(self, mitglied_nr):
        if not mitglied_nr:
            return None

        mitglied_nr = str(mitglied_nr).strip()

        if not mitglied_nr or mitglied_nr == "MV":
            return None

        gruppe = self.get_mitglied_group(mitglied_nr)

        if not gruppe:
            return None

        return "{0}/{1}/{2}".format(
            self.BASE_MITGLIED,
            gruppe,
            mitglied_nr
        )

    def get_interessent_path(self, mitgliedschaft):
        """
        Liefert den Nextcloud-Pfad eines Interessenten
        Beispiel:
            Mitgliedschaft 123456
            -> MVZH/Interessenten/123456
        """
        if not mitgliedschaft:
            return None

        if isinstance(mitgliedschaft, str):
            mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)

        if not mitgliedschaft.name:
            return None

        return "{0}/{1}".format(
            self.BASE_INTERESSENT,
            mitgliedschaft.name
        )


    def get_mitgliedschaft_path(self, mitgliedschaft):
        """
        Liefert abhängig von der Mitgliedschaft den korrekten Nextcloud-Pfad
        Reguläres Mitglied:
            MV03712836
            -> MVZH/Mitglieder/MV03712/MV03712836
        Interessent*in:
            status_c = Interessent*in
            mitglied_nr = MV
            -> MVZH/Interessenten/<Mitgliedschaft>
        """
        if not mitgliedschaft:
            return None

        if isinstance(mitgliedschaft, str):
            mitgliedschaft = frappe.get_doc("Mitgliedschaft", mitgliedschaft)

        mitglied_nr = (mitgliedschaft.get("mitglied_nr") or "").strip()
        status = mitgliedschaft.get("status_c")

        if status == "Interessent*in" and mitglied_nr == "MV":
            return self.get_interessent_path(mitgliedschaft)

        if mitglied_nr and mitglied_nr != "MV":
            return self.get_mitglied_path(mitglied_nr)

        return None

    def get_mitglied_beratung_path(self, mitglied_nr):
        """
        Liefert den Beratungs-Basisordner eines Mitglieds
        Beispiel:
            MV03712836
            -> MVZH/Mitglieder/MV03712/MV03712836/Beratungen
        """
        mitglied_path = self.get_mitglied_path(mitglied_nr)

        if not mitglied_path:
            return None

        return "{0}/{1}".format(
            mitglied_path,
            self.MITGLIED_BERATUNG_FOLDER
        )

    def get_mitgliedschaft_beratung_path(self, mitgliedschaft):
        """
        Liefert den Beratungs-Basisordner einer Mitgliedschaft
        Reguläres Mitglied:
            MVZH/Mitglieder/MV03712/MV03712836/Beratungen
        Interessent*in:
            MVZH/Interessenten/<Mitgliedschaft>/Beratungen
        """
        mitgliedschaft_path = self.get_mitgliedschaft_path(mitgliedschaft)

        if not mitgliedschaft_path:
            return None

        return "{0}/{1}".format(
            mitgliedschaft_path,
            self.MITGLIED_BERATUNG_FOLDER
        )

    def get_rsvmitglied_path(self, rsvmitglied):
        """RSV-Fall unter der Mitgliedschaft oder direkt unter der Sektion."""
        if isinstance(rsvmitglied, str):
            rsvmitglied = frappe.get_doc("RSVMitglied", rsvmitglied)
        base_path = self.BASE_SEKTION
        if rsvmitglied.get("mv_mitgliedschaft"):
            base_path = self.get_mitgliedschaft_path(rsvmitglied.mv_mitgliedschaft)
        if not base_path or not rsvmitglied.name:
            return None
        return "{0}/RSV/{1}".format(base_path, rsvmitglied.name)

    def ensure_folder(self, folder_path):
        '''
        Hilfsfunktion zur sicherstellung dass der Zielordner in der Nextcloud existiert.
        Sollte er fehlen, wird er hiermit erstellt.
        '''
        parts = [p for p in folder_path.split("/") if p]
        current = "/"
        with requests.Session() as s:
            s.auth = (self.USERNAME, self.APP_PASS)
            for p in parts:
                current = posixpath.join(current, p)
                url = self.join_webdav_path(current)
                # Existenz per PROPFIND Depth:0 prüfen
                head = s.request("PROPFIND", url, headers={"Depth": "0"}, verify=self.VERIFY_TLS)
                if head.status_code == 404:
                    mk = s.request("MKCOL", url, verify=self.VERIFY_TLS)
                    if mk.status_code not in (201, 405):
                        # 201=created, 405=already exists (je nach Setup)
                        mk.raise_for_status()

    def join_webdav_path(self, *parts):
        '''
        Hilfsfunktion zum zusammensetzen des Pfads als korrekte WebDAV-URL (posix, ohne doppelte //)
        '''
        path = posixpath.join(*parts)
        if not path.startswith("/"):
            path = "/" + path
        return self.WEBDAV_BASE + path

    def move_folder(self, src_folder_path, dst_folder_path, overwrite=True):
        """
        Verschiebt einen Ordner (inkl. aller enthaltenen Dateien/Unterordner)
        von src_folder_path nach dst_folder_path in der Nextcloud

        Pfade sind relativ zum Nextcloud-Root des Users, z.B.:
        src_folder_path = "Sektion1/Mitglieder/1234"
        dst_folder_path = "Sektion1/Mitglieder_alt/1234"
        """
        # Source- und Destination-Pfade „säubern“
        src_folder_path = src_folder_path.strip("/")
        dst_folder_path = dst_folder_path.strip("/")

        # Ziel-Elternordner sicherstellen (damit MOVE nicht scheitert)
        dst_parent = posixpath.dirname("/" + dst_folder_path)
        if dst_parent not in ("/", "", "."):
            self.ensure_folder(dst_parent)

        # Vollständige WebDAV-URLs aufbauen
        src_url = self.join_webdav_path("/" + src_folder_path)
        dst_url = self.join_webdav_path("/" + dst_folder_path)

        # MOVE per WebDAV
        with requests.Session() as s:
            s.auth = (self.USERNAME, self.APP_PASS)
            headers = {
                "Destination": dst_url,
                "Overwrite": "T" if overwrite else "F"
            }
            resp = s.request("MOVE", src_url, headers=headers, verify=self.VERIFY_TLS)

            # Gängige "OK"-Statuscodes: 201 Created, 204 No Content
            if resp.status_code not in (201, 204):
                frappe.log_error("status_code: {0}\nError: {1}\nsrc_url: {2}\ndst_url: {3}".format(resp.status_code, resp.text, src_url, dst_url))
                resp.raise_for_status()

    def upload_files(self, folder_path, files):
        """
        Lädt Dateien in den angegebenen Nextcloud-Ordner hoch.
        Bestehende Dateien mit gleichem Namen werden nicht überschrieben.
        files = Liste von (filename, bytes)

        Beispiele:
        1. Upload einer lokalen Datei:
        with open("/tmp/vertrag.pdf", "rb") as f:
            upload_files(
                ncs.get_mitglied_path(mitglied.mitglied_nr),
                [("vertrag.pdf", f.read())]
            )
        
        2. Upload ein Frappe-File-Doc:
        file_doc = frappe.get_doc("File", file_id)
        content = file_doc.get_content()   # liefert Bytes
        upload_files(
            ncs.get_mitglied_path(mitglied.mitglied_nr),
            [(file_doc.file_name, content)]
        )
        """
        folder_path = folder_path.strip("/")
        self.ensure_folder(folder_path)

        uploaded = []

        with requests.Session() as s:
            s.auth = (self.USERNAME, self.APP_PASS)

            for filename, file_bytes in files:
                mime_type, _ = mimetypes.guess_type(filename)
                mime_type = mime_type or "application/octet-stream"

                remote_path = posixpath.join("/", folder_path, filename)
                url = self.join_webdav_path(remote_path)
                print("URL: ", url)
                resp = s.put(
                    url,
                    data=file_bytes,
                    headers={"Content-Type": mime_type, "If-None-Match": "*"},
                    verify=self.VERIFY_TLS
                )
                print("resp: ", str(resp))
                if resp.status_code == 412:
                    frappe.throw(
                        '''
                            Eine Datei mit dem Namen "{0}" existiert bereits in diesem Ordner.<br>
                            Bitte benennen Sie die neue Datei um und laden Sie sie erneut hoch.<br>
                            Die bestehende Datei wurde nicht verändert.
                        '''.format(escape_html(filename)),
                        title="Dateiname bereits vorhanden"
                    )
                if resp.status_code not in (200, 201, 204):
                    resp.raise_for_status()
                
                file_id = self.get_nextcloud_file_id(remote_path)
                file_url = self.get_nextcloud_ui_url(file_id) if file_id else None

                uploaded.append({
                    "filename": filename,
                    "remote_path": remote_path,
                    "file_id": file_id,
                    "file_url": file_url,
                })
        return uploaded
    
    def download_file(self, remote_path):
        """
        Lädt eine Datei aus der Nextcloud per WebDAV herunter
        remote_path z.B.: /Sektion/Mitglieder/MV03712/MV03712836/datei.pdf
        """
        remote_path = "/" + remote_path.strip("/")
        url = self.join_webdav_path(remote_path)

        with requests.Session() as s:
            s.auth = (self.USERNAME, self.APP_PASS)

            resp = s.get(url, verify=self.VERIFY_TLS)

            if resp.status_code != 200:
                frappe.log_error(
                    "status_code: {0}\nError: {1}\nurl: {2}".format(
                        resp.status_code,
                        resp.text,
                        url
                    ),
                    "Nextcloud download_file failed"
                )
                resp.raise_for_status()

            return resp.content
    
    def delete_file(self, remote_path):
        remote_path = "/" + remote_path.strip("/")
        url = self.join_webdav_path(remote_path)

        with requests.Session() as s:
            s.auth = (self.USERNAME, self.APP_PASS)

            resp = s.delete(url, verify=self.VERIFY_TLS)

            if resp.status_code not in (204, 200, 404):
                resp.raise_for_status()

        return
    
    def get_nextcloud_file_id(self, remote_path):
        url = self.join_webdav_path(remote_path)

        body = """<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
  <d:prop>
    <oc:fileid/>
  </d:prop>
</d:propfind>
"""

        resp = requests.request(
            "PROPFIND",
            url,
            auth=(self.USERNAME, self.APP_PASS),
            headers={
                "Depth": "0",
                "Content-Type": "application/xml",
            },
            data=body,
            verify=self.VERIFY_TLS,
        )
        resp.raise_for_status()

        ns = {
            "d": "DAV:",
            "oc": "http://owncloud.org/ns",
        }

        root = ET.fromstring(resp.text)
        node = root.find(".//oc:fileid", ns)
        return node.text if node is not None else None


    def get_nextcloud_ui_url(self, file_id):
        return "{}/f/{}".format(self.BASE_ORIGIN.rstrip("/"), file_id)
        
    def format_bytes(self, size):
        if not isinstance(size, int):
            return "0 KB"
        
        kb = 1024
        mb = 1024 * 1024
        gb = 1024 * 1024 * 1024

        if size < mb:
            return "{:.2f} KB".format(size / kb)
        elif size < 100 * mb:
            return "{:.2f} MB".format(size / mb)
        else:
            return "{:.2f} GB".format(size / gb)

    def convert_nextcloud_file_to_pdf_with_onlyoffice(
        self,
        source_path,
        target_path=None,
        filetype=None,
        timeout=120,
        dt=None,
        dn=None
    ):
        """
        Konvertiert eine Datei aus der Nextcloud via ONLYOFFICE in ein PDF
        und speichert das PDF wieder in Nextcloud und in ERPNext.
        """

        if not self.IS_ENABLED:
            frappe.throw("Nextcloud ist nicht aktiviert.")

        source_path = "/" + source_path.strip("/")

        source_filename = posixpath.basename(source_path)
        source_folder = posixpath.dirname(source_path)

        if not filetype:
            filetype = source_filename.split(".")[-1].lower()

        if not target_path:
            base_name = ".".join(source_filename.split(".")[:-1]) or source_filename
            target_path = posixpath.join(source_folder, base_name + ".pdf")

        target_path = "/" + target_path.strip("/")
        target_folder = posixpath.dirname(target_path).strip("/")
        target_filename = posixpath.basename(target_path)

        document_server = frappe.db.get_value("MVD Settings", "MVD Settings", "onlyoffice_document_server")
        jwt_secret = get_decrypted_password("MVD Settings", "MVD Settings", 'onlyoffice_document_server_jwt', False)

        if not document_server:
            frappe.throw("onlyoffice_document_server fehlt")

        if not jwt_secret:
            frappe.throw("onlyoffice_jwt_secret fehlt")

        tmp_file = None

        try:
            # 1. Datei aus Nextcloud herunterladen
            source_content = self.download_file(source_path)

            # 2. Temporär als Frappe-File speichern damit ONLYOFFICE darauf zugreiffen kann
            tmp_file = save_file(
                fname=source_filename,
                content=source_content,
                dt=None,
                dn=None,
                folder="Home/Attachments",
                is_private=0
            )

            file_url = frappe.utils.get_url(tmp_file.file_url)

            # 3. ONLYOFFICE Payload bauen
            key = uuid.uuid4().hex

            payload_without_token = {
                "async": False,
                "filetype": filetype,
                "outputtype": "pdf",
                "title": source_filename,
                "key": key,
                "url": file_url.replace("http://", "https://").replace(":8000", "")
            }

            token = jwt.encode(
                payload_without_token,
                jwt_secret,
                algorithm="HS256"
            )

            if isinstance(token, bytes):
                token = token.decode("utf-8")

            payload = payload_without_token.copy()
            payload["token"] = token

            headers = {
                "Content-Type": "application/json"
            }

            converter_url = "{0}/converter?shardkey={1}".format(
                document_server.rstrip("/"),
                key
            )

            # 4. ONLYOFFICE Konvertierung (doc -> pdf)
            res = requests.post(
                converter_url,
                json=payload,
                headers=headers,
                timeout=timeout
            )

            res.raise_for_status()
            data = res.json()

            if data.get("error"):
                frappe.throw("ONLYOFFICE Conversion Error: {0}".format(data.get("error")))

            if not data.get("endConvert"):
                frappe.throw("ONLYOFFICE-Konvertierung wurde nicht abgeschlossen.")

            pdf_url = data.get("fileUrl")
            if not pdf_url:
                frappe.throw("ONLYOFFICE hat keine PDF-URL zurückgegeben.")

            # 5. PDF von ONLYOFFICE herunterladen
            pdf_res = requests.get(pdf_url, timeout=timeout)
            pdf_res.raise_for_status()

            # 6. PDF nach Nextcloud hochladen
            uploaded = self.upload_files(
                target_folder,
                [
                    (
                        target_filename,
                        pdf_res.content
                    )
                ]
            )

            # 7. File Record von PDF in ERPNext anlegen
            uploaded_file = uploaded[0] if uploaded else None

            if uploaded_file and uploaded_file.get("file_url"):
                pdf_erp_file = frappe.new_doc("File")
                pdf_erp_file.file_name = uploaded_file.get("filename")
                pdf_erp_file.file_url = uploaded_file.get("file_url")
                pdf_erp_file.nc_remote_path = uploaded_file.get("remote_path")
                pdf_erp_file.is_private = 1
                pdf_erp_file.folder = "Home/Attachments"
                pdf_erp_file.attached_to_doctype = dt
                pdf_erp_file.attached_to_name = dn
                pdf_erp_file.insert(ignore_permissions=True)

                uploaded_file["erpnext_file_name"] = pdf_erp_file.name
                uploaded_file["erpnext_file_url"] = pdf_erp_file.file_url
            
            return uploaded_file

        finally:
            # 8. Temporäres Frappe-File löschen
            if tmp_file:
                try:
                    frappe.delete_doc(
                        "File",
                        tmp_file.name,
                        ignore_permissions=True,
                        force=True
                    )
                    frappe.db.commit()
                except Exception:
                    frappe.log_error(
                        frappe.get_traceback(),
                        "ONLYOFFICE tmp file cleanup failed"
                    )

    def get_nextcloud_remote_path(self, file_id):
        """
            Ermittelt den Nextcloud-Pfad anhand einer file_id.
            Beispiel:
                file_id = 13759
                -> /Sektion/Mitglieder/1234/vertrag.pdf
        """

        url = "{0}/remote.php/dav/".format(
            self.BASE_ORIGIN.rstrip("/")
        )

        body = """<?xml version="1.0" encoding="UTF-8"?>
<d:searchrequest xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
    <d:basicsearch>
        <d:select>
            <d:prop>
                <oc:fileid/>
                <d:displayname/>
            </d:prop>
        </d:select>
        <d:from>
            <d:scope>
                <d:href>/files/{username}</d:href>
                <d:depth>infinity</d:depth>
            </d:scope>
        </d:from>
        <d:where>
            <d:eq>
                <d:prop>
                    <oc:fileid/>
                </d:prop>
                <d:literal>{file_id}</d:literal>
            </d:eq>
        </d:where>
        <d:orderby/>
    </d:basicsearch>
</d:searchrequest>
    """.format(
            username=self.USERNAME,
            file_id=file_id
        )

        resp = requests.request(
            "SEARCH",
            url,
            auth=(self.USERNAME, self.APP_PASS),
            headers={
                "Content-Type": "text/xml"
            },
            data=body,
            verify=self.VERIFY_TLS
        )

        resp.raise_for_status()
        root = ET.fromstring(resp.content)

        ns = {
            "d": "DAV:",
            "oc": "http://owncloud.org/ns",
        }

        response = root.find("d:response", ns)
        if response is None:
            return None
        
        href = response.find("d:href", ns)
        if href is None:
            return None

        href = urlparse.unquote(href.text)

        # Nextcloud liefert z.B.:
        # /remote.php/dav/files/xxx@yyy.com/joel/ichbineintest.odt

        marker = "/remote.php/dav/files/"

        if marker not in href:
            frappe.throw(
                "Unerwarteter Nextcloud WebDAV Pfad: {0}".format(href)
            )

        # Alles nach /remote.php/dav/files/
        path = href.split(marker, 1)[1]

        # Ersten Teil (= Nextcloud Username) entfernen
        parts = path.split("/", 1)

        if len(parts) < 2:
            return "/"

        remote_path = parts[1]
        return "/" + remote_path.strip("/")

    def download_file_to_tmp(self, remote_path):
        """
            Lädt eine Nextcloud-Datei nach /tmp.
            Beispiel:
                remote_path = /Sektion/Mitglieder/1234/vertrag.pdf
            Rückgabe:
                /tmp/vertrag.pdf
        """

        content = self.download_file(remote_path)
        filename = posixpath.basename(remote_path)
        tmp_path = "/tmp/{0}".format(filename)

        with open(tmp_path, "wb") as f:
            f.write(content)

        return tmp_path

    def download_file_url_to_tmp(self, file_url):
        """
            Lädt eine Nextcloud-Datei anhand einer UI-URL nach /tmp.
            Beispiel:
                https://cloud.erpnext.swiss/index.php/f/13759
            Rückgabe:
                /tmp/vertrag.pdf
        """

        file_id = file_url.rstrip("/").split("/")[-1]

        if not file_id.isdigit():
            frappe.throw("Ungültige Nextcloud File URL: {0}".format(file_url))

        remote_path = self.get_nextcloud_remote_path(file_id)

        if not remote_path:
            frappe.throw("Nextcloud File mit ID {0} wurde nicht gefunden.".format(file_id))

        return self.download_file_to_tmp(remote_path)

    def folder_exists(self, folder_path):
        """
            Prüft, ob ein Ordner in der Nextcloud existiert.
            Rückgabe:
                True  -> Ordner existiert
                False -> Ordner existiert nicht
        """
        folder_path = folder_path.strip("/")
        url = self.join_webdav_path("/" + folder_path)

        with requests.Session() as s:
            s.auth = (self.USERNAME, self.APP_PASS)

            resp = s.request(
                "PROPFIND",
                url,
                headers={"Depth": "0"},
                verify=self.VERIFY_TLS
            )

            if resp.status_code == 207:
                return True

            if resp.status_code == 404:
                return False

            resp.raise_for_status()

        return False

    def merge_folder(self, src_folder_path, dst_folder_path):
        """
            Führt den Inhalt eines Quellordners mit einem bestehenden Zielordner zusammen.
            - Unterordner werden rekursiv zusammengeführt
            - Dateien werden verschoben
            - Bestehende Dateien mit gleichem Namen werden NICHT überschrieben
            - Der Quellordner wird nach erfolgreichem Merge gelöscht
        """

        src_folder_path = src_folder_path.strip("/")
        dst_folder_path = dst_folder_path.strip("/")

        # Zielordner sicherstellen
        self.ensure_folder(dst_folder_path)

        def get_children(session, folder_path):
            folder_path = "/" + folder_path.strip("/")
            url = self.join_webdav_path(folder_path)

            body = """<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:">
    <d:prop>
        <d:resourcetype/>
    </d:prop>
</d:propfind>
"""

            resp = session.request(
                "PROPFIND",
                url,
                headers={
                    "Depth": "1",
                    "Content-Type": "application/xml"
                },
                data=body,
                verify=self.VERIFY_TLS
            )

            if resp.status_code != 207:
                resp.raise_for_status()

            root = ET.fromstring(resp.text)
            responses = root.findall("d:response", self.DAV_NS)

            children = []

            # Erste Response ist normalerweise der abgefragte Ordner selbst
            for response in responses[1:]:
                href_el = response.find("d:href", self.DAV_NS)

                if href_el is None or not href_el.text:
                    continue

                href = urlparse.unquote(href_el.text)

                marker = "/remote.php/dav/files/{0}".format(self.USERNAME)

                idx = href.find(marker)

                if idx >= 0:
                    remote_path = href[idx + len(marker):]
                else:
                    remote_path = href

                remote_path = "/" + remote_path.strip("/")

                prop = response.find("d:propstat/d:prop", self.DAV_NS)
                if prop is None:
                    continue

                resource_type = prop.find("d:resourcetype", self.DAV_NS)

                is_dir = (
                    resource_type is not None
                    and resource_type.find("d:collection", self.DAV_NS) is not None
                )

                children.append({
                    "path": remote_path,
                    "name": posixpath.basename(remote_path),
                    "is_dir": is_dir
                })

            return children

        def resource_exists(session, remote_path):
            remote_path = "/" + remote_path.strip("/")
            url = self.join_webdav_path(remote_path)

            resp = session.request(
                "PROPFIND",
                url,
                headers={"Depth": "0"},
                verify=self.VERIFY_TLS
            )

            if resp.status_code == 207:
                return True

            if resp.status_code == 404:
                return False

            resp.raise_for_status()

            return False

        def delete_folder(session, folder_path):
            folder_path = "/" + folder_path.strip("/")
            url = self.join_webdav_path(folder_path)

            resp = session.delete(
                url,
                verify=self.VERIFY_TLS
            )

            if resp.status_code not in (200, 204, 404):
                resp.raise_for_status()

        def merge(session, src_path, dst_path):
            children = get_children(session, src_path)

            for child in children:
                src_child = child["path"]

                dst_child = posixpath.join(
                    "/",
                    dst_path.strip("/"),
                    child["name"]
                )

                if child["is_dir"]:
                    # Ziel-Unterordner existiert bereits:
                    # Inhalte rekursiv zusammenführen
                    if resource_exists(session, dst_child):
                        merge(
                            session,
                            src_child,
                            dst_child
                        )

                        # Quell-Unterordner ist danach leer
                        delete_folder(
                            session,
                            src_child
                        )

                    else:
                        # Ziel-Unterordner existiert noch nicht:
                        # kompletten Ordner direkt verschieben
                        src_url = self.join_webdav_path(src_child)
                        dst_url = self.join_webdav_path(dst_child)

                        resp = session.request(
                            "MOVE",
                            src_url,
                            headers={
                                "Destination": dst_url,
                                "Overwrite": "F"
                            },
                            verify=self.VERIFY_TLS
                        )

                        if resp.status_code not in (201, 204):
                            resp.raise_for_status()

                else:
                    # Datei mit gleichem Namen darf nicht überschrieben werden
                    if resource_exists(session, dst_child):
                        frappe.throw(
                            "Nextcloud Merge nicht möglich: "
                            "Datei '{0}' existiert bereits im Zielordner '{1}'.".format(
                                child["name"],
                                dst_path
                            )
                        )

                    src_url = self.join_webdav_path(src_child)
                    dst_url = self.join_webdav_path(dst_child)

                    resp = session.request(
                        "MOVE",
                        src_url,
                        headers={
                            "Destination": dst_url,
                            "Overwrite": "F"
                        },
                        verify=self.VERIFY_TLS
                    )

                    if resp.status_code not in (201, 204):
                        resp.raise_for_status()

        with requests.Session() as s:
            s.auth = (self.USERNAME, self.APP_PASS)

            merge(
                s,
                src_folder_path,
                dst_folder_path
            )

            # Nach erfolgreichem Merge ist der Source-Ordner leer
            delete_folder(
                s,
                src_folder_path
            )

    def _get_mitglied_ui_url(self, mitglied_nr):
        """
        Liefert die vollständige Nextcloud-UI-URL zum Mitgliedsordner.

        Beispiel:
            MV03712836
            -> https://cloud.example.ch/apps/files/files?dir=%2FMVZH%2FMitglieder%2FMV03712%2FMV03712836
        """
        mitglied_path = self.get_mitglied_path(mitglied_nr)

        if not mitglied_path:
            return None

        return "{0}/apps/files/files?dir={1}".format(
            self.BASE_ORIGIN.rstrip("/"),
            urlparse.quote("/" + mitglied_path.strip("/"), safe="")
        )

# ----------------------------------------
# ---------- Funktions-Methoden ----------
# ----------------------------------------
def handle_mitgliedschafts_folder(mitglied):
    # Initialisiere globale Settings-Klasse
    sektion = mitglied.get("sektion_id")
    # global ncs
    ncs = NCSettings(sektion)

    # DoNothing wenn NextCloud in der Sektion deaktiviert
    if not ncs.IS_ENABLED:
        return

    interessent_path = ncs.get_interessent_path(mitglied)
    mitglied_path = ncs.get_mitglied_path(mitglied.get("mitglied_nr"))

    # Erstelle Sektions-Mitgliedschafts-Odner falls nicht vorhanden
    # oder verschiebe und umbenenne Sektions-Interessenten-Oder zu Sektions-Mitgliedschafts-Odner
    # oder führe Sektions-Interessenten-Oder und Sektions-Mitgliedschafts-Odner zusammen
    if mitglied.get("mitglied_nr") and mitglied.get("mitglied_nr") != "MV":
        try:
            if not ncs.folder_exists(interessent_path):
                ncs.ensure_folder(mitglied_path)
            else:
                if not ncs.folder_exists(mitglied_path):
                    ncs.move_folder(interessent_path, mitglied_path)
                else:
                    ncs.merge_folder(
                        interessent_path,
                        mitglied_path
                    )
        except Exception as err:
            frappe.log_error(str(err), "NextCloud: new_mitgliedschaft > ensure_folder")

    # Erstelle Sektions-Interessenten-Oder falls nicht vorhanden
    if (
        mitglied.get("status_c") == "Interessent*in"
        and mitglied.get("mitglied_nr") == "MV"
    ):
        try:
            ncs.ensure_folder(interessent_path)
        except Exception as err:
            frappe.log_error(
                str(err),
                "NextCloud: new_mitgliedschaft > ensure_folder"
            )

def handle_rsvmitglied_folder(rsvmitglied):
    """Ordner anlegen; Änderungen der Mitgliedschaft oder Sektion nachvollziehen."""
    ncs = NCSettings(rsvmitglied.get("sektion_id"))
    old_doc = rsvmitglied.get_doc_before_save()
    old_ncs = None
    if old_doc:
        old_ncs = ncs if old_doc.get("sektion_id") == rsvmitglied.get("sektion_id") else NCSettings(old_doc.get("sektion_id"))
    old_path = old_ncs.get_rsvmitglied_path(old_doc) if old_ncs and old_ncs.IS_ENABLED else None
    new_path = ncs.get_rsvmitglied_path(rsvmitglied) if ncs.IS_ENABLED else None

    if old_path and old_path != new_path and old_ncs.folder_exists(old_path):
        if not new_path:
            frappe.throw("Der bestehende Nextcloud-Ordner benötigt eine gültige Zielsektion und Mitgliedschaft.")
        # Bestehende Zielordner niemals überschreiben.
        old_ncs.move_folder(old_path, new_path, overwrite=False)
        files = frappe.get_all("File", filters={
            "attached_to_doctype": "RSVMitglied", "attached_to_name": rsvmitglied.name
        }, fields=["name", "nc_remote_path"])
        prefix = "/" + old_path.strip("/") + "/"
        for file in files:
            if file.nc_remote_path and ("/" + file.nc_remote_path.lstrip("/")).startswith(prefix):
                remote_path = "/" + file.nc_remote_path.lstrip("/")
                frappe.db.set_value("File", file.name, "nc_remote_path",
                    "/" + new_path.strip("/") + "/" + remote_path[len(prefix):])
    elif new_path:
        ncs.ensure_folder(new_path)


def new_beratung(beratung):
    # Initialisiere globale Settings-Klasse
    sektion = beratung.sektion_id
    ncs = NCSettings(sektion)

    # DoNothing wenn NextCloud in der Sektion deaktiviert
    if not ncs.IS_ENABLED:
        return

    # Beratung mit Mitgliedschaft
    if beratung.mv_mitgliedschaft:
        try:
            base_mitglied_beratung = ncs.get_mitgliedschaft_beratung_path(beratung.mv_mitgliedschaft)

            if base_mitglied_beratung:
                ncs.ensure_folder(
                    "{0}/{1}".format(
                        base_mitglied_beratung,
                        beratung.name
                    )
                )
                return

        except Exception as err:
            frappe.log_error(
                str(err),
                "NextCloud: new_beratung > ensure_folder (mit Mitgliedschaft)"
            )
            return

    # Beratung ohne Mitgliedschaft
    try:
        ncs.ensure_folder(
            "{0}/{1}".format(
                ncs.BASE_BERATUNG,
                beratung.name
            )
        )
    except Exception as err:
        frappe.log_error(
            str(err),
            "NextCloud: new_beratung > ensure_folder (ohne Mitgliedschaft)"
        )

def added_mitglied_to_beratung(beratung):
    # Initialisiere globale Settings-Klasse
    sektion = beratung.sektion_id
    ncs = NCSettings(sektion)

    # DoNothing wenn NextCloud in der Sektion deaktiviert
    if not ncs.IS_ENABLED:
        return

    if beratung.mv_mitgliedschaft:
        try:
            base_mitglied_beratung = ncs.get_mitgliedschaft_beratung_path(
                beratung.mv_mitgliedschaft
            )

            if not base_mitglied_beratung:
                return

            # Verschiebe Sektions-Beratungs-Ordner zum
            # Beratungs-Ordner der Mitgliedschaft
            ncs.move_folder(
                "{0}/{1}".format(
                    ncs.BASE_BERATUNG,
                    beratung.name
                ),
                "{0}/{1}".format(
                    base_mitglied_beratung,
                    beratung.name
                )
            )

        except Exception as err:
            frappe.log_error(
                str(err),
                "NextCloud: added_mitglied_to_beratung > move_folder"
            )

def changed_mitglied_in_beratung(beratung, old_id, new_id):
    # Initialisiere globale Settings-Klasse
    sektion = beratung.sektion_id
    ncs = NCSettings(sektion)

    # DoNothing wenn NextCloud in der Sektion deaktiviert
    if not ncs.IS_ENABLED:
        return

    if not old_id or not new_id:
        return

    try:
        old_base_mitglied_beratung = ncs.get_mitgliedschaft_beratung_path(old_id)
        new_base_mitglied_beratung = ncs.get_mitgliedschaft_beratung_path(new_id)

        if not old_base_mitglied_beratung or not new_base_mitglied_beratung:
            return

        ncs.move_folder(
            "{0}/{1}".format(
                old_base_mitglied_beratung,
                beratung.name
            ),
            "{0}/{1}".format(
                new_base_mitglied_beratung,
                beratung.name
            )
        )

    except Exception as err:
        frappe.log_error(
            str(err),
            "NextCloud: changed_mitglied_in_beratung > move_folder"
        )


"""
    Diese Mthode liefert einen rekursiven Baum aller Unterordner & Dateien unterhalb vom root_folder_path
    Soll nicht für die frappe-Tree-View genutzt werden, da dafür die nachfolgende Lazy-Children-Methode (list_children_tree) angedacht ist
"""
@frappe.whitelist()
def list_all_files_tree(sektion=None, mitglied=None, rsvmitglied=None):
    """
    Beispiel Ordner:
        {
            'type': 'folder',
            'name': 'YYY',
            'path': '/XXX/YYY/MV0000001/',
            'children': []
        }
    Beispiel File:
        {
            'type': 'file',
            'name': 'Example.md',
            'size': 1095,
            'fileid': '315'
        }
    """
    if rsvmitglied:
        rsvmitglied = frappe.get_doc("RSVMitglied", rsvmitglied)
        rsvmitglied.check_permission("read")
        sektion = rsvmitglied.sektion_id
        mitglied = None
    # Initialisiere Settings-Klasse
    if mitglied and not sektion:
        sektion = frappe.db.get_value("Mitgliedschaft", mitglied, "sektion_id") or None
    
    if not sektion:
        return
    
    ncs = NCSettings(sektion)

    # DoNothing wenn NextCloud in der Sektion deaktiviert
    if not ncs.IS_ENABLED:
        return
    
    root_folder_path = '{0}'.format(ncs.BASE_SEKTION)
    if mitglied:
        root_folder_path = ncs.get_mitgliedschaft_path(mitglied)
    if rsvmitglied:
        root_folder_path = ncs.get_rsvmitglied_path(rsvmitglied)
        if not root_folder_path:
            return []
    
    root_folder_path = (root_folder_path or "").strip("/")
    start_path = "/" + root_folder_path if root_folder_path else "/"

    # Schutz gegen Loops
    visited = set()

    def _propfind_children(session, folder_abs_path):
        """
        PROPFIND Depth:1 auf folder_abs_path (absolut, beginnt mit '/')
        Liefert Liste von Items (direkte Children, ohne den Ordner selbst)
        """
        url = ncs.join_webdav_path(folder_abs_path)

        body = """<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
  <d:prop>
    <d:resourcetype/>
    <d:getcontentlength/>
    <d:getcontenttype/>
    <d:getlastmodified/>
    <d:getetag/>
    <oc:fileid/>
  </d:prop>
</d:propfind>
"""
        resp = session.request(
            "PROPFIND",
            url,
            headers={"Depth": "1"},
            data=body.encode("utf-8"),
            verify=ncs.VERIFY_TLS
        )

        if resp.status_code != 207:
            frappe.log_error(
                "status_code: {status_code}\nError: {text}\nurl: {url}".format(status_code=resp.status_code, text=resp.text, url=url),
                "NextCloud: list_all_files_tree > PROPFIND"
            )
            resp.raise_for_status()

        root = ET.fromstring(resp.text)
        responses = root.findall("d:response", ncs.DAV_NS)

        items = []

        # Die erste response ist üblicherweise der Ordner selbst -> skip
        for r in responses[1:]:
            href_el = r.find("d:href", ncs.DAV_NS)
            if href_el is None or not href_el.text:
                continue

            href = href_el.text

            # href enthält /remote.php/dav/files/<user>/...
            marker = "/remote.php/dav/files/{user}".format(user=urlparse.quote(ncs.USERNAME))
            idx = href.find(marker)
            if idx >= 0:
                # beginnt mit /
                rel = href[idx + len(marker):]
            else:
                rel = href

            rel = urlparse.unquote(rel)
            if not rel.startswith("/"):
                rel = "/" + rel

            prop = r.find("d:propstat/d:prop", ncs.DAV_NS)
            if prop is None:
                continue

            rt = prop.find("d:resourcetype", ncs.DAV_NS)
            is_dir = (rt is not None and rt.find("d:collection", ncs.DAV_NS) is not None)

            size = prop.findtext("d:getcontentlength", default=None, namespaces=ncs.DAV_NS)
            ctype = prop.findtext("d:getcontenttype", default=None, namespaces=ncs.DAV_NS)
            etag = prop.findtext("d:getetag", default=None, namespaces=ncs.DAV_NS)
            lm = prop.findtext("d:getlastmodified", default=None, namespaces=ncs.DAV_NS)
            fileid = prop.findtext("oc:fileid", default=None, namespaces=ncs.DAV_NS)

            try:
                size_int = int(size) if (size is not None and str(size).strip() != "") else None
            except Exception:
                size_int = None

            items.append({
                "path": rel,
                "name": posixpath.basename(rel.rstrip("/")),
                "is_dir": is_dir,
                "size": ncs.format_bytes(size_int),
                "content_type": ctype,
                "etag": etag,
                "last_modified": lm,
                "fileid": fileid
            })

        return items

    def _build_node_for_folder(session, folder_abs_path):
        """
        Baut Folder-Node inkl. rekursiven children[]
        """
        folder_abs_path = folder_abs_path.rstrip("/") or "/"

        if folder_abs_path in visited:
            # Loop-Schutz: bereits besucht -> leeren Ordner zurückgeben
            return {
                "type": "folder",
                "name": posixpath.basename(folder_abs_path.rstrip("/")) if folder_abs_path != "/" else "",
                "path": folder_abs_path,
                "children": []
            }
        visited.add(folder_abs_path)

        node = {
            "type": "folder",
            "name": posixpath.basename(folder_abs_path.rstrip("/")) if folder_abs_path != "/" else "",
            "path": folder_abs_path,
            "children": []
        }

        children = _propfind_children(session, folder_abs_path)

        # sortieren (erst Ordner, dann Files (alphabetisch))
        children.sort(key=lambda x: (0 if x["is_dir"] else 1, (x["name"] or "").lower()))

        for item in children:
            if item["is_dir"]:
                child_folder_path = item["path"].rstrip("/") or "/"
                child_node = _build_node_for_folder(session, child_folder_path)
                # sicherstellen, dass Name/Path stimmen (falls Nextcloud mal komisch liefert)
                child_node["name"] = item["name"] or child_node.get("name")
                child_node["path"] = item["path"]
                node["children"].append(child_node)
            else:
                node["children"].append({
                    "type": "file",
                    "name": item["name"],
                    "path": item["path"],
                    "size": item["size"],
                    "content_type": item["content_type"],
                    "etag": item["etag"],
                    "last_modified": item["last_modified"],
                    "fileid": item["fileid"]
                })

        return node

    with requests.Session() as s:
        s.auth = (ncs.USERNAME, ncs.APP_PASS)
        return _build_node_for_folder(s, start_path)

@frappe.whitelist()
def list_children_tree(sektion=None, mitglied=None, parent=None, parent_path=None, rsvmitglied=None, **kwargs):
    """
    Lazy-Loader für frappe.ui.Tree
    Liefert direkte Children (Depth:1) eines Ordners als Tree-Nodes
    parent_path: absoluter Pfad ab root (z.B. "/MVZH/Mitglieder/12345")
    """

    if rsvmitglied:
        rsvmitglied = frappe.get_doc("RSVMitglied", rsvmitglied)
        rsvmitglied.check_permission("read")
        sektion = rsvmitglied.sektion_id
        mitglied = None
    
    # Sektion ermitteln
    if mitglied and not sektion:
        sektion = frappe.db.get_value("Mitgliedschaft", mitglied, "sektion_id") or None
    
    if not sektion:
        return

    # Settings
    ncs = NCSettings(sektion)

    # DoNothing wenn NextCloud in der Sektion deaktiviert
    if not ncs.IS_ENABLED:
        return

    # Root Pfad ermitteln
    root_folder_path = ncs.BASE_SEKTION
    if mitglied:
        root_folder_path = ncs.get_mitgliedschaft_path(mitglied)
    if rsvmitglied:
        root_folder_path = ncs.get_rsvmitglied_path(rsvmitglied)
        if not root_folder_path:
            return []

    root_folder_path = (root_folder_path or "").strip("/")
    start_path = "/" + root_folder_path if root_folder_path else "/"

    # Sub-Ordner Pfad ermitteln für Lazy-Load
    if parent in (None, "", "Files") and not parent_path:
        folder_abs_path = start_path
    else:
        folder_abs_path = (parent_path or parent or start_path or "/").strip()

    # normalisieren
    if not folder_abs_path.startswith("/"):
        folder_abs_path = "/" + folder_abs_path
    folder_abs_path = folder_abs_path.rstrip("/") or "/"
    if rsvmitglied:
        folder_abs_path = posixpath.normpath(folder_abs_path)
        if folder_abs_path != start_path and not folder_abs_path.startswith(start_path + "/"):
            frappe.throw("Der Ordner liegt ausserhalb dieses RSV-Falls.", frappe.PermissionError)
    
    def _propfind_children(session, folder_abs_path):
        url = ncs.join_webdav_path(folder_abs_path)

        body = """<?xml version="1.0"?>
<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
  <d:prop>
    <d:resourcetype/>
    <d:getcontentlength/>
    <d:getcontenttype/>
    <d:getlastmodified/>
    <d:getetag/>
    <oc:fileid/>
  </d:prop>
</d:propfind>
"""
        resp = session.request(
            "PROPFIND",
            url,
            headers={"Depth": "1"},
            data=body.encode("utf-8"),
            verify=ncs.VERIFY_TLS
        )

        # Ein fehlender Ordner wird im Dateibaum als leer angezeigt.
        # Wiederholtes Öffnen soll dafür keinen Error Log erzeugen.
        if resp.status_code == 404:
            return []

        if resp.status_code != 207:
            frappe.log_error(
                "status_code: {status_code}\nError: {text}\nurl: {url}".format(
                    status_code=resp.status_code, text=resp.text, url=url
                ),
                "NextCloud: list_children_tree > PROPFIND"
            )
            resp.raise_for_status()

        root = ET.fromstring(resp.text)
        responses = root.findall("d:response", ncs.DAV_NS)

        items = []

        # erste response ist der Ordner selbst -> skip
        for r in responses[1:]:
            href_el = r.find("d:href", ncs.DAV_NS)
            if href_el is None or not href_el.text:
                continue
            
            href = urlparse.unquote(href_el.text)

            marker = "/remote.php/dav/files/{user}".format(
                user=ncs.USERNAME
            )

            idx = href.find(marker)

            if idx >= 0:
                rel = href[idx + len(marker):]
            else:
                rel = href
            
            if not rel.startswith("/"):
                rel = "/" + rel

            prop = r.find("d:propstat/d:prop", ncs.DAV_NS)
            if prop is None:
                continue

            rt = prop.find("d:resourcetype", ncs.DAV_NS)
            is_dir = (rt is not None and rt.find("d:collection", ncs.DAV_NS) is not None)

            size = prop.findtext("d:getcontentlength", default=None, namespaces=ncs.DAV_NS)
            ctype = prop.findtext("d:getcontenttype", default=None, namespaces=ncs.DAV_NS)
            etag = prop.findtext("d:getetag", default=None, namespaces=ncs.DAV_NS)
            lm = prop.findtext("d:getlastmodified", default=None, namespaces=ncs.DAV_NS)
            fileid = prop.findtext("oc:fileid", default=None, namespaces=ncs.DAV_NS)

            try:
                size_int = int(size) if (size is not None and str(size).strip() != "") else None
            except Exception:
                size_int = None
            
            items.append({
                "path": rel.rstrip("/") if is_dir else rel,
                "name": posixpath.basename(rel.rstrip("/")),
                "is_dir": is_dir,
                "size": ncs.format_bytes(size_int),
                "content_type": ctype,
                "etag": etag,
                "last_modified": lm,
                "fileid": fileid,
                "nc_link": "{0}/apps/files/files/{1}?dir={2}".format(ncs.BASE_ORIGIN, urlparse.quote(str(fileid)), urlparse.quote(folder_abs_path))
            })

        return items

    with requests.Session() as s:
        s.auth = (ncs.USERNAME, ncs.APP_PASS)

        try:
            children = _propfind_children(s, folder_abs_path)
        except requests.exceptions.HTTPError:
            return []
        
        # sortieren: Ordner zuerst, dann Files
        children.sort(key=lambda x: (0 if x["is_dir"] else 1, (x["name"] or "").lower()))

        # WICHTIG: Tree braucht LISTE von Nodes (nicht root dict)
        nodes = []
        for item in children:
            if item["is_dir"]:
                d = {
                    "type": "folder",
                    "name": item["name"],
                    "path": item["path"],
                    "nc_link": item["nc_link"]
                }
                nodes.append({
                    "label": item["name"],
                    "title": item["name"],
                    "value": item["path"],
                    "expandable": True,
                    "data": d
                })
            else:
                d = {
                    "type": "file",
                    "name": item["name"],
                    "path": item["path"],
                    "size": item["size"],
                    "content_type": item["content_type"],
                    "etag": item["etag"],
                    "last_modified": item["last_modified"],
                    "fileid": item["fileid"],
                    "nc_link": item["nc_link"]
                }
                nodes.append({
                    "label": item["name"],
                    "title": item["name"],
                    "value": item["path"],
                    "expandable": False,
                    "data": d
                })

        return nodes

'''
    Nachfolgend die Methoden damit (zB via E-Mail-Dialog) Dateien aus der Nextcloud via ONLYOFFICE-Server
    in PDF konvertiert und heruntergeladen werden können
'''
@frappe.whitelist()
def convert_nextcloud_files_to_pdf(files, sektion, dt=None, dn=None):
    files = json.loads(files)
    convertet_files = []
    ncs = NCSettings(sektion=sektion)
    for file in files:
        f = frappe.get_doc("File", file)
        file_ncs = ncs
        source_path = f.nc_remote_path
        if f.attached_to_doctype == "RSVMitglied":
            f.check_permission("read")
            rsvmitglied = frappe.get_doc("RSVMitglied", f.attached_to_name)
            rsvmitglied.check_permission("write")
            file_ncs = NCSettings(rsvmitglied.sektion_id)
            if not file_ncs.IS_ENABLED:
                frappe.throw("Nextcloud ist für diesen RSV-Fall nicht aktiviert.")
            file_id = (f.file_url or '').rstrip('/').split('/')[-1]
            if not file_id.isdigit():
                frappe.throw("Die Nextcloud-Datei besitzt keine gültige File-ID.")
            source_path = file_ncs.get_nextcloud_remote_path(file_id)
            if not source_path:
                frappe.throw("Die Nextcloud-Datei wurde nicht gefunden.")
        target_path = source_path.replace(f.file_name, "PDF/{0}".format(f.file_name.replace(".odt", ".pdf").replace(".docx", ".pdf")))
        if f.attached_to_doctype == "RSVMitglied":
            target_path = posixpath.join(posixpath.dirname(source_path), "PDF",
                posixpath.splitext(posixpath.basename(source_path))[0] + ".pdf")
        result = file_ncs.convert_nextcloud_file_to_pdf_with_onlyoffice(
            source_path=source_path,
            target_path=target_path,
            dt=dt,
            dn=dn
        )
        convertet_files.append(result.get("erpnext_file_name"))
    return convertet_files

@frappe.whitelist()
def get_mitglied_ui_url(sektion=None, mitglied_nr=None, mitgliedschaft=None, rsvmitglied=None):
    if rsvmitglied:
        rsvmitglied = frappe.get_doc("RSVMitglied", rsvmitglied)
        rsvmitglied.check_permission("read")
        sektion = rsvmitglied.sektion_id
    if not sektion:
        return

    ncs = NCSettings(sektion)
    if not ncs.IS_ENABLED:
        return

    if rsvmitglied:
        path = ncs.get_rsvmitglied_path(rsvmitglied)
    elif mitgliedschaft:
        path = ncs.get_mitgliedschaft_path(mitgliedschaft)
    else:
        path = ncs.get_mitglied_path(mitglied_nr)

    if not path:
        return

    return "{0}/apps/files/files?dir={1}".format(
        ncs.BASE_ORIGIN.rstrip("/"),
        urlparse.quote("/" + path.strip("/"), safe="")
    )
