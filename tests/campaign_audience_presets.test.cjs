const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function workspace(audience, call) {
    const labels = new Map();
    const frappe = {
        call,
        show_alert() {},
        pages: { 'email-campaign-studio': {} },
        ui: { FilterGroup: class { constructor(options) { Object.assign(this, options); } } },
        model: { with_doctype: (_doctype, done) => done() },
    };
    const context = { frappe, __: text => text };
    const filename = path.join(__dirname, '../finbyzreach/finbyzreach/page/email_campaign_studio/email_campaign_studio.js');
    vm.runInNewContext(fs.readFileSync(filename, 'utf8') + '\nglobalThis.Studio = EmailCampaignStudio;', context);
    const studio = Object.create(context.Studio.prototype);
    studio.audienceForm = { get_value: field => field === 'audience_doctype' ? audience : 'Customer' };
    studio.$root = { find: selector => ({
        text(value) { labels.set(selector, value); return this; },
        toggle() { return this; }, removeClass() { return this; }, addClass() { return this; },
    }) };
    studio.filterGroups = [];
    studio.clearSelectedSegment = () => {};
    studio.handleAudienceRuleChange = () => {};
    studio.applyIncludeFilterGroups = groups => { studio.applied = JSON.parse(JSON.stringify(groups)); return Promise.resolve(); };
    return { studio, labels };
}

// frappe.call can return a jQuery-style thenable that has no finally method.
function deferred(promise) {
    return {
        then(onFulfilled, onRejected) {
            return deferred(promise.then(onFulfilled, onRejected));
        },
    };
}

test('loading a segment with a Frappe thenable applies the saved audience', async () => {
    const filters = [[['Lead', 'status', '=', 'Lead']]];
    const excludeFilters = [[['Lead', 'disabled', '=', 1]]];
    const { studio } = workspace('Lead', options => {
        assert.equal(options.method, 'finbyzreach.segments.get_segment_filters');
        assert.equal(options.args.segment_name, 'Saved audience');
        return deferred(Promise.resolve({ message: {
            audience_doctype: 'Lead',
            segment_type: 'Static',
            filters,
            exclude_filters: excludeFilters,
            exclude_email_groups: ['Suppressed'],
        } }));
    });
    studio.applyingSegmentSelection = true;
    studio.applyExcludeFilterGroups = async groups => {
        assert.deepEqual(studio.applied, filters);
        studio.excluded = groups;
    };
    studio.handleAudienceRuleChange = keepSegment => { studio.keptSegment = keepSegment; };

    await studio.loadSegment('Saved audience');

    assert.deepEqual(studio.excluded, excludeFilters);
    assert.deepEqual(studio.exclude_email_groups, ['Suppressed']);
    assert.equal(studio.activeStaticSegment, true);
    assert.equal(studio.keptSegment, true);
    assert.equal(studio.applyingSegmentSelection, false);
});

test('a failed segment request releases the selection lock', async () => {
    const error = new Error('Segment unavailable');
    const { studio } = workspace('Lead', () => deferred(Promise.reject(error)));
    studio.applyingSegmentSelection = true;

    await assert.rejects(studio.loadSegment('Unavailable segment'), error);

    assert.equal(studio.applyingSegmentSelection, false);
});

test('Contact presets use only actual Contact fields and never Lead disabled', async () => {
    const { studio, labels } = workspace('Contact');
    studio.syncAudienceControls();
    assert.equal(labels.get("[data-audience-preset='active-email'] span:last-child"), 'Contacts with email (not opted out)');
    assert.equal(labels.get("[data-audience-preset='all-email'] span:last-child"), 'All contacts with email');
    const metadata = JSON.parse(fs.readFileSync(path.join(__dirname, '../../frappe/frappe/contacts/doctype/contact/contact.json'), 'utf8'));
    const fields = new Set(metadata.fields.map(field => field.fieldname));
    await studio.applyAudiencePreset('active-email');
    assert.deepEqual(studio.applied, [[['Contact', 'unsubscribed', '=', 0], ['Contact', 'email_id', 'is', 'set']]]);
    assert.ok(studio.applied.flat().every(([doctype, field]) => doctype === 'Contact' && fields.has(field)));
    await studio.applyAudiencePreset('all-email');
    assert.deepEqual(studio.applied, [[['Contact', 'email_id', 'is', 'set']]]);
    await studio.applyAudiencePreset('clear');
    assert.deepEqual(studio.applied, []);
    assert.equal(studio.presetFilters, null);
});

for (const audience of ['Lead', 'Customer']) {
    test(`${audience} active preset retains its audience fields`, async () => {
        const { studio } = workspace(audience);
        await studio.applyAudiencePreset('active-email');
        assert.ok(studio.applied.flat().every(([doctype]) => doctype === audience));
        assert.deepEqual(studio.applied[0][0], [audience, 'disabled', '=', 0]);
    });
}

test('switching to Contact clears rules while preserving the designed email', async () => {
    const { studio } = workspace('Contact');
    studio.presetFilters = [[['Lead', 'disabled', '=', 0]]];
    studio.contentForm = { set_value: () => assert.fail("Changing the audience must preserve the email") };
    studio.renderManualExclusions = () => {};
    studio.applyExcludeFilterGroups = groups => { studio.excluded = groups; return Promise.resolve(); };
    studio.queuePreview = () => {};
    await studio.changeAudienceType();
    assert.equal(studio.presetFilters, null);
    assert.deepEqual(studio.applied, []);
    assert.equal(studio.excluded.length, 0);
    assert.equal(studio.makeEmbeddedFilterGroup({}, () => {}).doctype, 'Contact');
});
