"""Segment condition on sales documents: "bought product X in the last 6 months".

Date, product and status always apply to the same document. The date counts back from today, so people
enter and leave an active segment as time passes.
"""
import frappe
from frappe import _
from frappe.utils import cint

# Date fields a marketer can choose from. The first one is the document's own date.
DOCUMENTS = {
    'Quotation': ('transaction_date',),
    'Sales Order': ('transaction_date', 'delivery_date'),
    'Delivery Note': ('posting_date',),
    'Sales Invoice': ('posting_date',),
}
AUDIENCES = {'Contact': tuple(DOCUMENTS), 'Customer': tuple(DOCUMENTS), 'Lead': ('Quotation',)}
CANCELLED = 2


def document_condition(doctype, node):
    from finbyzreach.segment_service import _permitted, _require_read
    target = node.get('doctype')
    if target not in AUDIENCES.get(doctype, ()):
        frappe.throw(_('{0} is not available for {1} segments').format(_(target or 'Document'), _(doctype)))
    _require_read(target)
    document = frappe.qb.DocType(target)
    matching = (frappe.qb.from_(document)
                .where(document.name.isin(_permitted(target)))
                .where(_date_rule(target, node) & _status_rule(document, target, node)))
    if node.get('item_code') or node.get('item_group'):
        matching = matching.where(document.name.isin(_documents_with_item(target, node)))
    return _audience_rule(doctype, target, document, matching, cint(node.get('use_primary_contact')))


def _date_rule(target, node):
    from finbyzreach.segment_service import relative_date_condition
    if node.get('field') not in DOCUMENTS[target]:
        frappe.throw(_('Choose a valid relative date rule'))
    return relative_date_condition(target, node)


def _status_rule(document, target, node):
    status = node.get('status')
    if not status:
        return document.docstatus < CANCELLED
    options = (frappe.get_meta(target).get_field('status').options or '').split('\n')
    if status not in options:
        frappe.throw(_('{0} is not a status of {1}').format(status, _(target)))
    return document.status == status


def _documents_with_item(target, node):
    from finbyzreach.app_activity import _items
    row = frappe.qb.DocType(f'{target} Item')
    return frappe.qb.from_(row).select(row.parent).where(row.item_code.isin(_items(node)))


def _audience_rule(doctype, target, document, matching, use_primary_contact):
    """Which people of the audience the matching documents belong to."""
    name = frappe.qb.DocType(doctype).name
    customer = document.party_name if target == 'Quotation' else document.customer
    if doctype == 'Contact':
        person = document.contact_person
        rule = name.isin(matching.where(person.isnotnull() & (person != '')).select(person))
        if use_primary_contact:
            rule |= name.isin(_primary_contacts(target, document, matching, customer))
        return rule
    if target == 'Quotation':
        matching = matching.where(document.quotation_to == doctype)
    return name.isin(matching.where(customer.isnotnull()).select(customer))


def _primary_contacts(target, document, matching, customer):
    """The customer's primary contact, only for documents that name no contact person."""
    company = frappe.qb.DocType('Customer')
    query = (matching.join(company).on(company.name == customer)
             .where(document.contact_person.isnull() | (document.contact_person == ''))
             .where(company.customer_primary_contact.isnotnull() & (company.customer_primary_contact != '')))
    if target == 'Quotation':
        query = query.where(document.quotation_to == 'Customer')
    return query.select(company.customer_primary_contact)


def document_text(node):
    """One sentence for the segment's change log."""
    amount, unit = node.get('amount'), _(node.get('unit') or 'days')
    rule = {'older_than': _('more than {0} {1} ago'), 'within_next': _('in the next {0} {1}')}.get(
        node.get('comparison'), _('in the last {0} {1}')).format(amount, unit)
    label = frappe.get_meta(node.get('doctype')).get_label(node.get('field'))
    parts = [f"{_(node.get('doctype'))}, {_(label)} {rule}"]
    if node.get('item_code'):
        parts.append(_('product {0}').format(node['item_code']))
    if node.get('item_group'):
        parts.append(_('product group {0}').format(node['item_group']))
    parts.append(_('status {0}').format(_(node['status'])) if node.get('status') else _('not cancelled'))
    if cint(node.get('use_primary_contact')):
        parts.append(_("or the customer's primary contact"))
    return ', '.join(parts)
