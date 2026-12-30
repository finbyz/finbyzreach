"""Segment conditions on activity that another installed app records.

An app lists its activities with the hook ``reach_segment_activities``: a function that returns
``{key: activity}``. An activity is a dict with

- ``label`` and ``group``: how the field picker shows it
- ``doctype``: what the user must be able to read to filter by it
- ``people(audience_doctype)``: query of the people it is about, with the columns user and person
  (person is the name of the audience record), or None when the audience is not supported
- ``rows()``: query with one row per activity and the columns user, customer, moment, record,
  item_code and amount. Rows with the same record count once.
- ``has_item`` and ``has_amount``: whether item_code and amount are filled
- ``check_rows``: record is the name of a ``doctype`` document, so its permissions apply per row

The Segment builder needs no change for a new activity, and works without any such app.
"""
import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import add_to_date, cint, flt, now_datetime

CONDITIONS = ('happened', 'not_happened', 'last_before')
MAX_TIMES = 1000


def activities():
    found = {}
    for method in frappe.get_hooks('reach_segment_activities'):
        found.update(frappe.get_attr(method)())
    return found


def _activity(node):
    activity = activities().get(node.get('activity'))
    if not activity:
        frappe.throw(_('This activity is not available: {0}').format(node.get('activity')))
    return activity


def _cutoff(node):
    """The start of the period, or None for "at any time"."""
    from finbyzreach.segment_service import RELATIVE_LIMITS
    amount, unit = cint(node.get('amount')), node.get('unit') or 'days'
    if unit not in RELATIVE_LIMITS:
        frappe.throw(_('Choose a valid relative date rule'))
    if not amount and node.get('condition') == 'happened':
        return None
    if not 1 <= amount <= RELATIVE_LIMITS[unit]:
        frappe.throw(_('Enter a number between 1 and {0} {1}').format(RELATIVE_LIMITS[unit], _(unit)))
    return add_to_date(now_datetime(), **{unit: -amount})


def _items(node):
    """Query of the chosen items: a product with its variants, a group with its subgroups."""
    item = frappe.qb.DocType('Item')
    query = frappe.qb.from_(item).select(item.name)
    if code := node.get('item_code'):
        if not frappe.db.exists('Item', code):
            frappe.throw(_('Product {0} does not exist').format(code))
        query = query.where((item.name == code) | (item.variant_of == code))
    if group := node.get('item_group'):
        bounds = frappe.db.get_value('Item Group', group, ['lft', 'rgt'])
        if not bounds:
            frappe.throw(_('Product group {0} does not exist').format(group))
        groups = frappe.qb.DocType('Item Group')
        query = query.where(item.item_group.isin(
            frappe.qb.from_(groups).select(groups.name).where((groups.lft >= bounds[0]) & (groups.rgt <= bounds[1]))))
    return query


COLUMNS = ('moment', 'record', 'item_code', 'amount')


def _hits(doctype, people, rows):
    """Every activity with the audience record it belongs to, in the column person."""
    person, event = people.as_('activity_person'), rows.as_('activity_event')
    columns = [event[column] for column in COLUMNS]
    by_user = (frappe.qb.from_(event).join(person).on(person.user == event.user)
               .select(person.person.as_('person'), *columns))
    if doctype != 'Customer':
        return by_user
    # An activity that names its customer belongs to that customer only. Two plain matches, because
    # "customer or user" in one join makes MariaDB compare every activity with every customer.
    by_customer = (frappe.qb.from_(event).select(event.customer.as_('person'), *columns)
                   .where(event.customer.isnotnull()))
    return by_customer * by_user.where(event.customer.isnull())


def activity_condition(doctype, node):
    from finbyzreach.segment_service import _permitted, _require_read
    activity = _activity(node)
    condition = node.get('condition')
    if condition not in CONDITIONS:
        frappe.throw(_('Choose a valid condition for {0}').format(activity['label']))
    people = activity['people'](doctype)
    if people is None:
        frappe.throw(_('{0} is not available for {1} segments').format(activity['label'], _(doctype)))
    _require_read(activity['doctype'])
    times = cint(node.get('times')) or 1
    if not 1 <= times <= MAX_TIMES:
        frappe.throw(_('Enter a number between 1 and {0}').format(MAX_TIMES))

    cutoff = _cutoff(node)
    event = _hits(doctype, people, activity['rows']()).as_('activity_hit')
    matching = frappe.qb.from_(event).select(event.person)
    if activity.get('check_rows'):
        matching = matching.where(event.record.isin(_permitted(activity['doctype'])))
    if node.get('item_code') or node.get('item_group'):
        if not activity.get('has_item'):
            frappe.throw(_('{0} cannot be filtered by product').format(activity['label']))
        matching = matching.where(event.item_code.isin(_items(node)))
    if flt(node.get('min_amount')):
        if not activity.get('has_amount'):
            frappe.throw(_('{0} cannot be filtered by value').format(activity['label']))
        matching = matching.where(event.amount >= flt(node['min_amount']))

    # Only people the activity is about: somebody without a login did not "not visit".
    person = people.as_('activity_person')
    name = frappe.qb.DocType(doctype).name
    about = name.isin(frappe.qb.from_(person).select(person.person))
    recent = matching.where(event.moment >= cutoff) if cutoff else matching
    if condition == 'last_before' and not cint(node.get('include_never')):
        return about & name.isin(matching) & name.notin(recent)
    if times > 1:
        recent = recent.groupby(event.person).having(Count(event.record).distinct() >= times)
    return about & (name.isin(recent) if condition == 'happened' else name.notin(recent))


def activity_text(node):
    """One sentence for the segment's change log."""
    activity = activities().get(node.get('activity')) or {}
    amount, unit = node.get('amount'), _(node.get('unit') or 'days')
    if node.get('condition') == 'last_before':
        rule = _('last time more than {0} {1} ago').format(amount, unit)
        if cint(node.get('include_never')):
            rule = _('{0}, or never').format(rule)
    elif node.get('condition') == 'not_happened':
        rule = _('did not happen in the last {0} {1}').format(amount, unit)
    else:
        rule = _('happened in the last {0} {1}').format(amount, unit) if cint(amount) else _('happened at any time')
    parts = [f"{activity.get('label') or node.get('activity')}: {rule}"]
    if cint(node.get('times')) > 1:
        parts.append(_('at least {0} times').format(node['times']))
    if node.get('item_code'):
        parts.append(_('product {0}').format(node['item_code']))
    if node.get('item_group'):
        parts.append(_('product group {0}').format(node['item_group']))
    if flt(node.get('min_amount')):
        parts.append(_('value at least {0}').format(node['min_amount']))
    return ', '.join(parts)


@frappe.whitelist(methods=['GET'])
def available_activities(audience_doctype):
    """What the field picker offers this user for this audience."""
    frappe.has_permission('Reach Segment', 'read', throw=True)
    return [
        {'key': key, 'label': activity['label'], 'group': activity['group'], 'hint': activity.get('hint') or '',
         'has_item': cint(activity.get('has_item')), 'has_amount': cint(activity.get('has_amount')),
         'condition': activity.get('condition') or 'happened',
         'can_read': cint(bool(frappe.has_permission(activity['doctype'], 'read')))}
        for key, activity in activities().items() if activity['people'](audience_doctype) is not None
    ]
