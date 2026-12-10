import frappe
from frappe.permissions import add_permission, update_permission_property

ROLLE = "MV_Sektion_Bearbeiten"

def execute():
    # Rolle für Mitarbeitende, die einzelne Felder der Sektion (Permlevel 0) bearbeiten dürfen.
    # Die Zuweisung an die Role Profiles erfolgt manuell.
    if not frappe.db.exists("Role", ROLLE):
        frappe.get_doc({
            "doctype": "Role",
            "role_name": ROLLE,
            "desk_access": 1
        }).insert(ignore_permissions=True)

    # Ohne Custom DocPerm gelten die Berechtigungen aus sektion.json
    if not frappe.db.exists("Custom DocPerm", {"parent": "Sektion"}):
        return

    leserecht_ergaenzen(ROLLE, 0)
    update_permission_property("Sektion", ROLLE, 0, "write", 1)

    # Die gesperrten Felder liegen neu auf Permlevel 1: Wer die Sektion lesen darf, soll sie weiterhin sehen
    lesende = frappe.get_all("Custom DocPerm", filters={"parent": "Sektion", "permlevel": 0, "read": 1}, fields=["role"])
    for rolle in set(perm.role for perm in lesende):
        leserecht_ergaenzen(rolle, 1)

    frappe.clear_cache(doctype="Sektion")

def leserecht_ergaenzen(rolle, permlevel):
    if frappe.db.exists("Custom DocPerm", {"parent": "Sektion", "role": rolle, "permlevel": permlevel}):
        update_permission_property("Sektion", rolle, permlevel, "read", 1)
        return

    add_permission("Sektion", rolle, permlevel)
    # Custom DocPerm setzt Export standardmässig auf 1
    update_permission_property("Sektion", rolle, permlevel, "export", 0)
