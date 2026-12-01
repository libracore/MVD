# -*- coding: utf-8 -*-
# Copyright (c) 2025-2026, libracore and contributors
# For license information, please see license.txt

from __future__ import unicode_literals

import frappe
from frappe.utils import cint, validate_email_address
from tqdm import tqdm

# Fixed source and target: later domain changes must not alter this patch.
LEGACY_WEB_LOGIN_SUFFIX = '@web.account'
WEB_LOGIN_SUFFIX = '@webaccount.local'


def quote(value):
    return '`{0}`'.format(value.replace('`', '``'))


def new_name(alias='u'):
    return "LOWER(CONCAT(SUBSTRING_INDEX({0}.name, '@', 1), %s))".format(alias)


def execute(dry_run=False):
    """Migrate technical password accounts, which have no ERP document activity.

    No per-user rename_doc, no temporary tables, no DDL, no internal commits.
    User remains the indexed lookup table until its names are changed last.
    """
    users = frappe.get_all('User', filters={'name': ['like', '%' + LEGACY_WEB_LOGIN_SUFFIX]},
        fields=['name'], order_by='name')
    renames = [(row.name, (row.name[:-len(LEGACY_WEB_LOGIN_SUFFIX)] + WEB_LOGIN_SUFFIX).lower()) for row in users]
    result = {'renames': renames, 'conflicts': []}
    if not renames:
        return result

    targets = set(row.name.lower() for row in frappe.get_all('User',
        filters={'name': ['like', '%' + WEB_LOGIN_SUFFIX]}, fields=['name']))
    targets.update(row.name.lower() for row in frappe.db.sql("""
        SELECT DISTINCT name FROM `__Auth` WHERE doctype = 'User' AND name LIKE %s
    """, ('%' + WEB_LOGIN_SUFFIX,), as_dict=True))
    result['conflicts'] = [new for old, new in renames if new in targets]
    if result['conflicts']:
        if cint(dry_run):
            return result
        frappe.throw('Zielkonten oder Passwortdaten existieren bereits: {0}'
            .format(', '.join(result['conflicts'])))

    children = sorted(set('tab' + field.options for field in frappe.get_meta('User').get_table_fields()))
    required = ['tabUser', '__Auth'] + children
    optional = ['tabContact', 'tabContact Email', 'tabSessions', 'tabPWD Reset Hash Expiry', '__global_search']
    tables = required + optional
    schema = frappe.db.sql("""
        SELECT t.TABLE_NAME AS table_name, t.ENGINE AS engine,
            c.CHARACTER_MAXIMUM_LENGTH AS name_length,
            c.CHARACTER_SET_NAME AS name_charset, c.COLLATION_NAME AS name_collation
        FROM information_schema.TABLES t
        LEFT JOIN information_schema.COLUMNS c ON c.TABLE_SCHEMA = t.TABLE_SCHEMA
            AND c.TABLE_NAME = t.TABLE_NAME AND c.COLUMN_NAME = 'name'
        WHERE t.TABLE_SCHEMA = DATABASE() AND t.TABLE_NAME IN ({0})
    """.format(', '.join(['%s'] * len(tables))), tuple(tables), as_dict=True)
    schema = {row.table_name: row for row in schema}
    missing = sorted(set(required) - set(schema))
    if missing:
        frappe.throw('Benutzertabellen fehlen: {0}'.format(', '.join(missing)))
    # Search data is a derived cache (MyISAM in v12); all account data must roll back.
    non_transactional = [table for table in tables if table in schema and table != '__global_search'
        and (schema[table].engine or '').lower() != 'innodb']
    if non_transactional:
        frappe.throw('Kontodaten müssen InnoDB verwenden: {0}'.format(', '.join(non_transactional)))
    for old, new in renames:
        if len(new) > cint(schema['tabUser'].name_length) or not validate_email_address(new):
            frappe.throw('Ungültiger Zielbenutzer: {0}'.format(new))
    if cint(dry_run):
        result['mode'] = 'technical_accounts_bulk'
        return result
    if not frappe.conf.maintenance_mode:
        frappe.throw('Web-Login-Migration nur im Wartungsmodus ausführen.')

    suffixes = (WEB_LOGIN_SUFFIX, '%' + LEGACY_WEB_LOGIN_SUFFIX)
    operations = []
    operations.append(('Passwortdaten', 'UPDATE `__Auth` a INNER JOIN `tabUser` u ON u.name = a.name '
        'SET a.name = {0} WHERE a.doctype = \'User\' AND u.name LIKE %s'.format(new_name()), suffixes))
    for table in children:
        operations.append((table, 'UPDATE {0} t INNER JOIN `tabUser` u ON u.name = t.parent '
            'SET t.parent = {1} WHERE t.parenttype = \'User\' AND u.name LIKE %s'
            .format(quote(table), new_name()), suffixes))
    if 'tabContact' in schema:
        if 'tabContact Email' in schema:
            operations.append(('Kontakt-E-Mails', 'UPDATE `tabContact Email` t '
                'INNER JOIN `tabContact` c ON c.name = t.parent INNER JOIN `tabUser` u ON u.name = c.user '
                'SET t.email_id = {0} WHERE t.parenttype = \'Contact\' AND t.email_id = u.name '
                'AND u.name LIKE %s'.format(new_name()), suffixes))
        operations.append(('Kontakte', 'UPDATE `tabContact` c INNER JOIN `tabUser` u ON u.name = c.user '
            'SET c.email_id = IF(c.email_id = u.name, {0}, c.email_id), c.user = {0} '
            'WHERE u.name LIKE %s'.format(new_name()),
            (WEB_LOGIN_SUFFIX, WEB_LOGIN_SUFFIX, '%' + LEGACY_WEB_LOGIN_SUFFIX)))
    sessions = []
    if 'tabSessions' in schema:
        sessions = frappe.db.sql('SELECT s.sid FROM `tabSessions` s INNER JOIN `tabUser` u ON u.name = s.user '
            'WHERE u.name LIKE %s', ('%' + LEGACY_WEB_LOGIN_SUFFIX,))
    for table in ('tabSessions', 'tabPWD Reset Hash Expiry'):
        if table in schema:
            operations.append((table, 'DELETE t FROM {0} t INNER JOIN `tabUser` u ON u.name = t.user '
                'WHERE u.name LIKE %s'.format(quote(table)), ('%' + LEGACY_WEB_LOGIN_SUFFIX,)))
    if '__global_search' in schema:
        # Preserve existing search entries without rebuilding every User document.
        # IGNORE only concerns disposable search-key collisions, never account data.
        # Old v12 search tables can use a different charset/collation than User.
        # Convert the search value, keeping the indexed User.name column bare.
        user_name = schema['tabUser']
        search_name = 'CONVERT(s.name USING {0}) COLLATE {1}'.format(
            quote(user_name.name_charset), quote(user_name.name_collation))
        operations.append(('Suchverweise', 'UPDATE IGNORE `__global_search` s '
            'INNER JOIN `tabUser` u ON u.name = {0} SET s.name = {1} '
            'WHERE s.doctype = \'User\' AND u.name LIKE %s'.format(search_name, new_name()), suffixes))
    operations.append(('Benutzerkonten', 'UPDATE `tabUser` u SET u.name = {0}, u.email = {0}, '
        'u.reset_password_key = \'\' WHERE u.name LIKE %s'.format(new_name()),
        (WEB_LOGIN_SUFFIX, WEB_LOGIN_SUFFIX, '%' + LEGACY_WEB_LOGIN_SUFFIX)))

    with tqdm(total=len(operations), desc='Web-Login-Migration', unit=' Schritt', dynamic_ncols=True) as progress:
        for label, sql, values in operations:
            progress.set_postfix_str(label)
            frappe.db.sql(sql, values)
            if label == 'Benutzerkonten' and frappe.db._cursor.rowcount != len(renames):
                frappe.throw('Anzahl der migrierten Benutzer stimmt nicht; Migration wird zurückgerollt.')
            progress.update(1)
    # No remaining SQL writes after this point. Redis itself is not transactional.
    for session in sessions:
        frappe.cache().hdel('session', session[0])
        frappe.cache().hdel('last_db_session_update', session[0])
    frappe.clear_cache()
    return result
