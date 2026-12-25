// Who is ticked in the send window: the same cases the server is tested with
// (crm_app/tests/test_default_recipient_cases.py), so the two cannot drift apart. Invented data only.
import fs from 'fs';
import path from 'path';
import { defaultRecipients, DocumentKind } from './defaultRecipients';

const cases: { name: string; contacts: any[]; expected: Record<string, string[]> }[] = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, '../../../crm_app/tests/fixtures/default_recipient_cases.json'), 'utf8'));
// The server's defaults for a new contact; the API sends every one of these.
const stored = { contact_type: 'Other', is_active: true, notification_types: [],
  receives_quote_emails: true, receives_contract_emails: true, receives_invoice_emails: true };

test.each(cases.map((one) => [one.name, one] as const))('%s', (_, one) => {
  const contacts = one.contacts.map((contact) => ({ ...stored, ...contact }));
  const kinds: DocumentKind[] = ['quote', 'contract', 'invoice', 'receipt'];
  kinds.forEach((kind) => expect([kind, defaultRecipients(contacts, kind)]).toEqual([kind, one.expected[kind]]));
});
