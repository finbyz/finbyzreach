import frappe
from frappe.model.document import Document


class ReachSegment(Document):
    def validate(self):
        from finbyzreach.segment_service import validate_segment
        validate_segment(self)

    def on_update(self):
        before = self.get_doc_before_save()
        if not self.archived and self.snapshot_pending_generation and before and before.archived:
            frappe.enqueue('finbyzreach.segment_snapshots.build',segment_name=self.name,
                generation=self.snapshot_pending_generation,queue='long',enqueue_after_commit=True)
        if not self.archived and not self.snapshot_pending_generation and (not before or any(
            before.get(key) != self.get(key) for key in ('segment_type','filter_groups_json','filter_expression_json',
                'exclude_filters_json','exclude_segments_json','exclude_email_groups_json','archived','snapshot_generation'))):
            from finbyzreach.segment_automation import schedule_reconciliation
            schedule_reconciliation(self.name)

    def on_trash(self):
        from finbyzreach.segment_service import assert_unused, MEMBER
        assert_unused(self, blocking=True)
        from finbyzreach.segment_automation import segment_references
        dependent = [row.name for row in frappe.get_all('Reach Segment',fields=['name','exclude_segments_json','filter_expression_json'])
                     if row.name != self.name and self.name in segment_references(row)]
        if dependent:
            frappe.throw(frappe._('Segment is referenced by: {0}').format(', '.join(dependent)))
        from finbyzreach.segment_service import PURGE_INLINE_LIMIT, purge_segment_rows
        if frappe.db.count(MEMBER, {'segment': self.name}) > PURGE_INLINE_LIMIT:
            # A big segment is cleared in the background, so the delete request does not time out
            # or hold row locks for minutes. Nothing reads these rows once the segment is gone.
            frappe.enqueue('finbyzreach.segment_service.purge_large_segment', segment_name=self.name,
                queue='long', enqueue_after_commit=True)
        else:
            purge_segment_rows(self.name)
