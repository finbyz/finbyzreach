const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function studioWithSenderForm() {
    const frappe = { call() {}, show_alert() {}, pages: { 'email-campaign-studio': {} }, ui: {} };
    const context = { frappe, __: text => text };
    const filename = path.join(__dirname, '../finbyzreach/finbyzreach/page/email_campaign_studio/email_campaign_studio.js');
    vm.runInNewContext(fs.readFileSync(filename, 'utf8') + '\nglobalThis.Studio = EmailCampaignStudio;', context);
    const studio = Object.create(context.Studio.prototype);
    const field = { df: {}, refreshed: 0, refresh() { this.refreshed += 1; } };
    studio.senderForm = { get_field: name => (name === 'reply_to' ? field : null) };
    return { studio, field };
}

const SERVER_OPTIONS = [
    { value: '', label: 'Sending mailbox (no separate Reply-To)' },
    { value: '@contact_owner', label: 'The owner of each contact' },
    { value: 'info@example.com', label: 'info@example.com' },
];
const values = field => Array.from(field.df.options.map(option => option.value));

test('the Reply-To select shows exactly what the server allows', () => {
    const { studio, field } = studioWithSenderForm();
    studio.setReplyToOptions(SERVER_OPTIONS);
    assert.deepEqual(values(field), ['', '@contact_owner', 'info@example.com']);
    assert.equal(field.refreshed, 1);
});

test('an address a campaign already has stays visible even when it is no longer offered', () => {
    const { studio, field } = studioWithSenderForm();
    studio.setReplyToOptions(SERVER_OPTIONS, 'old@example.com');
    assert.deepEqual(values(field), ['', '@contact_owner', 'info@example.com', 'old@example.com']);
});

test('a saved address that is offered is not listed twice', () => {
    const { studio, field } = studioWithSenderForm();
    studio.setReplyToOptions(SERVER_OPTIONS, 'info@example.com');
    assert.deepEqual(values(field), ['', '@contact_owner', 'info@example.com']);
});

test('opening another campaign drops the previous campaign\'s legacy address', () => {
    const { studio, field } = studioWithSenderForm();
    studio.setReplyToOptions(SERVER_OPTIONS, 'old@example.com');
    studio.setReplyToOptions(null, 'other@example.com');
    assert.deepEqual(values(field), ['', '@contact_owner', 'info@example.com', 'other@example.com']);
    studio.setReplyToOptions(null);
    assert.deepEqual(values(field), ['', '@contact_owner', 'info@example.com']);
});

test('before the server answers, only the sending mailbox is offered', () => {
    const { studio, field } = studioWithSenderForm();
    studio.setReplyToOptions(null);
    assert.deepEqual(values(field), ['']);
});

// A stand-in that accepts any property read or call, so a method can run to the end without the page around it.
function anything() {
    const target = function () {};
    return new Proxy(target, {
        get: (_, key) => (key === Symbol.toPrimitive ? () => '' : key === 'then' ? undefined : anything()),
        apply: () => anything(),
    });
}

test('opening a new campaign does not read a saved campaign', async () => {
    const { studio, field } = studioWithSenderForm();
    const REAL = new Set(['applyNewCampaignDefaults', 'setReplyToOptions']);
    const runner = new Proxy(studio, {
        get: (target, key) => (REAL.has(key) || Object.hasOwn(target, key) ? target[key] : anything()),
        set: (target, key, value) => { target[key] = value; return true; },
    });
    runner.runBootstrapStep = async (label, step) => step();
    runner.segmentPreset = () => ({});
    runner.setBootstrapFormValues = async () => {};
    runner.replyToOptions = SERVER_OPTIONS;
    field.df.options = [{ value: 'old@example.com', label: 'old@example.com' }];
    await runner.applyNewCampaignDefaults({});
    assert.deepEqual(values(field), ['', '@contact_owner', 'info@example.com']);
});
