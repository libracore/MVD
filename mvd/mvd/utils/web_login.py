# -*- coding: utf-8 -*-
# Copyright (c) 2026, libracore and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from email.utils import parseaddr


WEB_LOGIN_SUFFIX = '@webaccount.local'
PREVIOUS_WEB_LOGIN_SUFFIX = '@web.account'
LEGACY_WEB_LOGIN_SUFFIX = '@login.ch'


def get_web_login_user(mitglied_nr):
    return '{0}{1}'.format(mitglied_nr, WEB_LOGIN_SUFFIX).lower()


def get_web_login_member_number(user):
    if user.lower().endswith(WEB_LOGIN_SUFFIX):
        return user[:-len(WEB_LOGIN_SUFFIX)].upper()
    return user


def is_web_login_user(user):
    email = parseaddr(user or '')[1].lower()
    return email.endswith((WEB_LOGIN_SUFFIX, PREVIOUS_WEB_LOGIN_SUFFIX, LEGACY_WEB_LOGIN_SUFFIX))


def validate_reset_password(doc, method=None):
    if is_web_login_user(doc.name) or is_web_login_user(doc.email):
        frappe.throw('Bitte setzen Sie Ihr Passwort über die Mitglieder-Website zurück.')
