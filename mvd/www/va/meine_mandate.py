from __future__ import unicode_literals
import frappe
from frappe.utils import cint, formatdate
import io
import os
import zipfile
from urllib.parse import unquote
from mvd.mvd.doctype.rsvmandat.rsvmandat import get_authorized_rsvmandat, get_rsv_mandat_languages, get_va_from_user

no_cache = 1

# Status der RSV-Mitglieder, die eine VA sieht (#2292): «Eingereicht» und «Vergeben» = offen,
# «Abgeschlossen» und «Rückzug» = geschlossen (unter «Geschlossene/Alle Mandate»)
VA_STATUS_OFFEN = ('Eingereicht', 'Vergeben')
VA_STATUS = VA_STATUS_OFFEN + ('Abgeschlossen', 'Rückzug')

def get_context(context):
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=/va/meine-mandate"
        raise frappe.Redirect
    
    context.card_lists, context.detail_cards = get_cards()
    
    return context

def get_anzahl_rsvmitglieder(rsv_mandat):
    # RSV-Mitglieder des Mandats, die die VA sieht (gleich wie die Liste in der Detailansicht)
    return frappe.db.sql(
        """
            SELECT COUNT(`name`)
            FROM `tabRSVMitglied`
            WHERE `rsvmandat` = %(mandat)s
            AND `status` IN %(status)s
        """,
        {"mandat": rsv_mandat, "status": VA_STATUS}
    )[0][0]

def get_cards():
    def get_card(details):
        # Jedes der VA zugeteilte Mandat mit mind. einem RSV-Mitglied in VA_STATUS wird
        # angezeigt, unabhängig vom Typ (EM/KGM/GGM) (#2292)
        qty = get_anzahl_rsvmitglieder(details.name)

        card_template = """
            <article class="case-card" {style} data-mandat="{mandat}" data-mandattyp="{typ}" data-closestatus="{close_status}" onclick="show_detail_card('{mandat}')">
                <div class="badges">
                    <span class="badge">{typ}</span>
                    <span class="badge">Anz. Mitglieder: {qty}</span>
                    <span class="badge open">✔</span>
                    {closed_batch}
                </div>
                <h3>{titel}</h3>
                <p>{kurzbeschrieb}</p>
                <div class="case-footer">
                    <span>Frist: {frist}</span>
                    <span>Details ansehen</span>
                </div>
            </article>
        """.format(
                titel=details.bezeichnung or details.name,
                kurzbeschrieb=details.kurzbeschrieb or '',
                mandat=details.name,
                typ=details.typ,
                qty=qty,
                frist=details.frist or '-',
                close_status=mandat.get("close_status"),
                style='style="display: none;"' if cint(mandat.get("close_status")) == 1 else '',
                closed_batch='<span class="badge urgent">Abgeschlossen</span>' if cint(mandat.get("close_status")) == 1 else ''
            )

        return card_template
    
    def get_detail_card(mandat, mandat_sprachen):
        def get_einzelmandat_details(mandat):
            return_data = """"""

            einzelmandat_template = """
                <div class="section">
                    <h4>Mitglied {loop}</h4>
                    <table style="width: 90%;">
                        {doppelversicherung}
                        <tr>
                            <td>Kostengutsprache</td>
                            <td>{kostengutsprache}</td>
                        </tr>
                        <tr>
                            <td>Name Mietpartei</td>
                            <td>{mietpartei}</td>
                        </tr>
                        <tr>
                            <td>Mietobjekt</td>
                            <td>{mietobjekt}</td>
                        </tr>
                        <tr>
                            <td>RSV-Mitglied Fallnr.</td>
                            <td>{fallnummer}</td>
                        </tr>
                        <tr>
                            <td>RSV-Mitglied Status</td>
                            <td>{status}</td>
                        </tr>
                    </table>
                </div>

                <div class="section">
                    <h4>Beschreibung</h4>
                    <p>
                        {beschreibung}
                    </p>
                </div>
                <div class="section">
                    <div class="actions">
                            <button class="btn-primary" onclick="download_zip('{mandat_name}')">Daten als Zip-File herunterladen</button>
                            {close_rsvmitglied_btn}
                    </div>
                </div>
                <hr>
            """

            einzelmandate = frappe.db.sql(
                """
                    SELECT
                        m.*
                    FROM `tabRSVMitglied` m
                    WHERE m.rsvmandat = %(mandat)s
                    AND m.`status` IN %(status)s
                    GROUP BY m.name
                """,
                {"mandat": mandat.name, "status": VA_STATUS},
                as_dict=True
            )

            loop = 1
            for einzelmandat in einzelmandate:
                doppelversicherung = ''
                if cint(einzelmandat.doppelversicherung) == 1:
                    doppelversicherung = """
                        <p>⚠️ Doppelversicherung: {0}</p>
                    """.format(einzelmandat.doppelversicherung_bei)
                
                close_rsvmitglied_btn = ''
                # if einzelmandat.status != 'Abgeschlossen':
                #     close_rsvmitglied_btn = """<button class="btn-primary" onclick="close_rsvmitglied('{mandat_name}')">RSV-Mitglied schliessen</button>""".format(mandat_name=einzelmandat.name)
                
                return_data += einzelmandat_template.format(
                                                        beschreibung=einzelmandat.beschreibung or '-',
                                                        loop=loop,
                                                        mandat_name=einzelmandat.name,
                                                        mietpartei="{0} {1}".format(einzelmandat.vorname, einzelmandat.nachname),
                                                        doppelversicherung=doppelversicherung,
                                                        mietobjekt="{0} {1}, {2} {3}".format(einzelmandat.strasse, einzelmandat.hausnummer, einzelmandat.plz, einzelmandat.ort),
                                                        fallnummer=einzelmandat.fallnummer,
                                                        close_rsvmitglied_btn=close_rsvmitglied_btn,
                                                        status=einzelmandat.status,
                                                        kostengutsprache=formatdate(einzelmandat.kostengutsprache_datum, "dd.MM.yyyy") if cint(einzelmandat.kostengutsprache) == 1 else ''
                                                    )
                loop += 1
            
            return return_data
        
        qty = get_anzahl_rsvmitglieder(mandat.name)

        rsv_mandat_close_btn = ''
        if cint(mandat.get("close_status")) != 1:
            rsv_mandat_close_btn = """
                <div class="actions">
                    <button class="btn-primary" onclick="close_rsvmandat('{mandat}')">RSV-Mandat schliessen</button>
                </div>
            """.format(mandat=mandat.name)
        
        detail_card_template = """
            <section class="detail hidden" data-belongstomandat="{mandat}">
                <div class="detail-header">
                    <div>
                        <h2>{titel}</h2>
                        <p class="detail-subtitle">
                        {kurzbeschrieb}
                        </p>
                    </div>
                    {closed_batch}
                </div>

                {rsv_mandat_close_btn}

                <div class="section">
                    <table style="width: 90%;">
                        <tr>
                            <td><b>Anz. Einzelmandate</b></td>
                            <td>{qty}</td>
                        </tr>
                        <tr>
                            <td><b>RSV-Mandat Fallnr.</b></td>
                            <td>{fallnummer}</td>
                        </tr>
                        <tr>
                            <td><b>Typ</b></td>
                            <td>{typ}</td>
                        </tr>
                        <tr>
                            <td><b>Thema</b></td>
                            <td>{thema}</td>
                        </tr>
                        <tr>
                            <td><b>Sprache</b></td>
                            <td>{language}</td>
                        </tr>
                        <tr>
                            <td><b>Gegenseite Vermieterin</b></td>
                            <td>{vermieterin}</td>
                        </tr>
                        <tr>
                            <td><b>Gegenseite Verwaltung</b></td>
                            <td>{verwaltung}</td>
                        </tr>
                        <tr>
                            <td><b>Schlichtungsbehörde</b></td>
                            <td>{schlichtungsbehoerde}</td>
                        </tr>
                        <tr>
                            <td><b>Frist</b></td>
                            <td>{frist}</td>
                        </tr>
                        <tr>
                            <td><b>Verhandlungsdatum</b></td>
                            <td>{verhandlungsdatum}</td>
                        </tr>
                    </table>
                </div>

                {einzelmandat_details}
            </section>
        """.format(
                mandat=mandat.name,
                titel=mandat.bezeichnung or mandat.name,
                language=mandat_sprachen,
                qty=qty,
                typ=mandat.typ,
                kurzbeschrieb=mandat.kurzbeschrieb or '',
                frist=mandat.frist or '-',
                verhandlungsdatum=mandat.verhandlungsdatum or '-',
                einzelmandat_details=get_einzelmandat_details(mandat),
                fallnummer=mandat.fallnummer or '',
                thema=mandat.themen,
                vermieterin=mandat.vermieterin,
                verwaltung=mandat.verwaltung,
                schlichtungsbehoerde=mandat.schlichtungsbehoerde,
                rsv_mandat_close_btn=rsv_mandat_close_btn,
                closed_batch='<span class="status-pill-red">Abgeschlossen</span>' if cint(mandat.get("close_status")) == 1 else ''
            )

        return detail_card_template
    va_user = get_va_from_user(frappe.session.user)
    if not va_user:
        # Login ist keiner VA zugeordnet: nichts anzeigen (sonst würde nach anwalt = '' gesucht)
        return [], []

    mandate = frappe.db.sql(
        """
            SELECT
                m.`name`,
                m.`bezeichnung`,
                m.`typ`,
                m.`publikation_per`,
                m.`kurzbeschrieb`,
                m.`frist`,
                m.`verhandlungsdatum`,
                m.`verwaltung`,
                m.`vermieterin`,
                m.`schlichtungsbehoerde`,
                m.`fallnummer`,
                GROUP_CONCAT(t.`thema` ORDER BY t.`idx` SEPARATOR '<br>') AS `themen`,
                NULL AS `close_status`
            FROM `tabRSVMandat` m
            LEFT JOIN `tabRSV Thema MultiTable` t
                ON t.`parent` = m.`name`
            WHERE m.`anwalt` = %(user)s
            AND EXISTS (
                SELECT 1
                FROM `tabRSVMitglied` r
                WHERE r.`rsvmandat` = m.`name`
                AND r.`status` IN %(status)s
            )
            GROUP BY
                m.`name`,
                m.`bezeichnung`,
                m.`typ`,
                m.`publikation_per`,
                m.`kurzbeschrieb`,
                m.`frist`,
                m.`verhandlungsdatum`,
                m.`verwaltung`,
                m.`vermieterin`,
                m.`schlichtungsbehoerde`,
                m.`fallnummer`
            ORDER BY
                m.`publikation_per` ASC,
                m.`typ` ASC
        """,
        {"user": va_user, "status": VA_STATUS},
        as_dict=True
    )
    
    cards = []
    detail_cards = []
    
    # Ergänzen der Mandat-Objekte mit Close-Flags
    for mandat in mandate:
        mandat['close_status'] = 1 if check_if_is_closed(mandat.name) else 0

    # Sortieren der Mandat-Objekte nach Close-Flags
    mandate = sorted(
        mandate,
        key=lambda x: x.get("close_status") != 0
    )

    # Verarbeiten der Mandat-Objekte
    for mandat in mandate:
        cards.append(get_card(mandat))
        mandat_sprachen = get_rsv_mandat_languages(mandat.name)
        detail_cards.append(get_detail_card(mandat, mandat_sprachen))
    
    return cards, detail_cards

@frappe.whitelist()
def download_zip(mandat=None, token=None):
    if frappe.session.user == "Guest":
        frappe.throw("Bitte melden Sie sich an, um die ZIP-Datei herunterzuladen.", frappe.PermissionError)

    if token:
        mandat = frappe.db.get_value("RSVMitglied", {"download_token": token}, "name")
    if not mandat:
        frappe.throw("Der Download-Link ist ungültig.", frappe.DoesNotExistError)

    m = frappe.get_doc("RSVMitglied", mandat)
    get_authorized_rsvmandat(m.rsvmandat)

    if not m.zip_file:
        frappe.throw("Für dieses RSV-Mitglied ist keine ZIP-Datei hinterlegt.")

    file_path = resolve_file_path(m.zip_file)
    if not file_path or not os.path.isfile(file_path):
        frappe.throw("Die ZIP-Datei wurde nicht gefunden.", frappe.DoesNotExistError)

    with open(file_path, "rb") as f:
        file_content = f.read()

    frappe.local.response.filename = os.path.basename(file_path)
    frappe.local.response.filecontent = file_content
    frappe.local.response.type = "download"

def resolve_file_path(file_url):
    file_url = unquote(file_url)

    if file_url.startswith("/private/files/"):
        filename = file_url.replace("/private/files/", "", 1)
        return frappe.get_site_path("private", "files", filename)

    if file_url.startswith("/files/"):
        filename = file_url.replace("/files/", "", 1)
        return frappe.get_site_path("public", "files", filename)

    return None

@frappe.whitelist()
def close_rsvmitglied(rsv_mitglied):
    rsvm = frappe.get_doc("RSVMitglied", rsv_mitglied)
    get_authorized_rsvmandat(rsvm.rsvmandat)
    _close_rsvmitglied(rsvm)
    return

def _close_rsvmitglied(rsvm):
    rsvm.status = 'Abgeschlossen'
    rsvm.save(ignore_permissions=True)

@frappe.whitelist()
def upload_abschluss_file(rsv_mandat):
    mandat = get_authorized_rsvmandat(rsv_mandat)
    file = frappe.request.files.get('file')
    if not file or not file.filename:
        frappe.throw("Bitte eine Datei auswählen.")

    file_doc = frappe.get_doc({
        "doctype": "File",
        "attached_to_doctype": "RSVMandat",
        "attached_to_name": mandat.name,
        "folder": "Home",
        "file_name": file.filename,
        "is_private": 1,
        "content": file.stream.read()
    })
    file_doc.save(ignore_permissions=True)
    return file_doc

@frappe.whitelist()
def close_rsvmandat(rsv_mandat, verfahrensinstanz, feedback=None):
    mandat = get_authorized_rsvmandat(rsv_mandat)
    if not verfahrensinstanz:
        frappe.throw("Bitte eine Verfahrensinstanz auswählen.")

    if int(verfahrensinstanz) > 1 and not feedback:
        frappe.throw(
            "Bei dieser Verfahrensinstanz ist ein Feedback erforderlich."
        )

    mandat.verfahrensinstanz = verfahrensinstanz
    mandat.feedback = feedback
    mandat.save(ignore_permissions=True)

    rsv_mitglieder = frappe.db.sql(
        """
            SELECT `name`
            FROM `tabRSVMitglied`
            WHERE `rsvmandat` = %s
            AND `status` IN %s
        """, (mandat.name, VA_STATUS_OFFEN),
        as_dict=True
    )
    for rsv_mitglied in rsv_mitglieder:
        _close_rsvmitglied(frappe.get_doc("RSVMitglied", rsv_mitglied.name))

    return True

def check_if_is_closed(rsv_mandat):
    # Geschlossen, wenn kein RSV-Mitglied mehr offen (VA_STATUS_OFFEN) ist
    return not frappe.db.exists("RSVMitglied", {"rsvmandat": rsv_mandat, "status": ("in", VA_STATUS_OFFEN)})
