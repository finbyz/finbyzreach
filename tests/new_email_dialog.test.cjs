const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('Emails New opens the Marketing Studio', () => {
    const destination = '/desk/megasol-marketing-sidebar/email-campaign-studio?new=example';
    let opened;
    const frappe = {
        listview_settings: {}, provide() {}, email_template_builder: {},
        megasol_marketing: {studio_url: () => destination, go: url => { opened = url; }},
    };
    vm.runInNewContext(
        fs.readFileSync(path.join(__dirname, '../finbyzreach/public/js/doctype_list_js/email_template_list.js'), 'utf8'),
        {frappe, __: text => text},
    );
    frappe.listview_settings['Email Template'].primary_action();
    assert.equal(opened, destination);
});
