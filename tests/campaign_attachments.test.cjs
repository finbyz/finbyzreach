const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function studio(files = []) {
    const uploads = [];
    const messages = [];
    let html = '';
    const wrapper = { html(value) { html = value; return this; }, find() { return { on() {} }; } };
    const frappe = {
        pages: { 'email-campaign-studio': {} },
        ui: { FileUploader: class { constructor(options) { uploads.push(options); } } },
        utils: { escape_html: text => String(text) },
        msgprint: message => messages.push(message),
        call: () => Promise.resolve({ message: frappe.callResult }),
    };
    const context = { frappe, __: (text, args) => args ? text.replace(/\{(\d)\}/g, (_, i) => args[i]) : text };
    const filename = path.join(__dirname, '../finbyzreach/finbyzreach/page/email_campaign_studio/email_campaign_studio.js');
    vm.runInNewContext(fs.readFileSync(filename, 'utf8') + '\nglobalThis.Studio = EmailCampaignStudio;', context);
    const instance = Object.create(context.Studio.prototype);
    instance.attachments = files;
    instance.contentForm = { get_field: () => ({ $wrapper: wrapper }) };
    return { instance, uploads, messages, frappe, html: () => html };
}

test('the attachment list shows names, size used out of 12 MB and a remove button', () => {
    const { instance, html } = studio([{ name: 'F1', file_name: 'price list.pdf', file_size: 2 * 1048576 }]);
    instance.renderAttachments();
    assert.match(html(), /price list\.pdf/);
    assert.match(html(), /2\.0 MB of 12 MB used/);
    assert.match(html(), /data-remove-attachment/);
});

test('a file that pushes the total over 12 MB is refused with a message', () => {
    const { instance, uploads, messages } = studio([{ name: 'F1', file_name: 'a.pdf', file_size: 10 * 1048576 }]);
    instance.addAttachment();
    uploads[0].on_success({ name: 'F2', file_name: 'b.pdf', file_size: 3 * 1048576 });
    assert.equal(instance.attachments.length, 1);
    assert.match(messages[0], /limit is 12 MB/);
    uploads[0].on_success({ name: 'F3', file_name: 'c.pdf', file_size: 1048576 });
    assert.deepEqual(Array.from(instance.attachments, file => file.name), ['F1', 'F3']);
});

test('a frozen campaign shows its attachments without add or remove buttons', () => {
    const { instance, html } = studio([{ name: 'F1', file_name: 'a.pdf', file_size: 1024 }]);
    instance.campaignEditable = false;
    instance.renderAttachments();
    assert.doesNotMatch(html(), /data-add-attachment|data-remove-attachment/);
});

test('the A/B test state says what is happening and a tie goes to A', () => {
    const { instance, html } = studio();
    let content = '';
    // renderAbState also shows or hides the A/B section through jQuery's closest() and toggleClass().
    const section = { toggleClass() { return this; } };
    const wrapper = { html(value) { content = value; return this; }, closest: () => section };
    instance.contentForm = { get_field: () => ({ $wrapper: wrapper }), get_value: () => 1 };
    instance.abStatus = { status: '', winner: '' };
    instance.renderAbState();
    assert.match(content, /tie goes to email A/);
    instance.abStatus = { status: 'Decided', winner: 'B', variants: { A: { sent: 10, opened: 2, clicked: 0 }, B: { sent: 10, opened: 6, clicked: 1 } } };
    instance.renderAbState();
    assert.match(content, /Email B won and was sent to the rest/);
    assert.match(content, /Email B: 10 sent, 6 opened, 1 clicked/);
    instance.abStatus = { status: 'Testing', winner: '' };
    instance.renderAbState();
    assert.match(content, /test is running/);
    void html;
});

test('the Studio warns when the chosen email has no unsubscribe link, unless it is Transactional', async () => {
    const { instance, frappe } = studio();
    let warning = '';
    const wrapper = { find: () => ({ html(value) { warning = value; } }) };
    let topic = 'Newsletter';
    instance.contentForm = { get_field: () => ({ $wrapper: wrapper }), get_value: name => name === 'subscription_topic' ? topic : 'My email' };
    instance.templateStateRequest = 1;
    frappe.callResult = { has_unsubscribe: false };
    await instance.showUnsubscribeWarning('My email', 1);
    assert.match(warning, /no unsubscribe link/);
    assert.match(warning, /cannot be scheduled/);
    warning = '';
    topic = 'Transactional';
    await instance.showUnsubscribeWarning('My email', 1);
    assert.equal(warning, '');
    topic = 'Newsletter';
    frappe.callResult = { has_unsubscribe: true };
    await instance.showUnsubscribeWarning('My email', 1);
    assert.equal(warning, '');
    frappe.callResult = { has_unsubscribe: null };
    await instance.showUnsubscribeWarning('My email', 1);
    assert.equal(warning, '', 'no warning when the link cannot be checked');
    await instance.showUnsubscribeWarning('My email', 2);
    assert.equal(warning, '', 'a newer request wins');
});
