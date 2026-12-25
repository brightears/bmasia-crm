/** Which layout the contract PDF uses. */
export const CONTRACT_PDF_FORMATS = [
  { value: 'standard', label: 'Standard contract' },
  { value: 'corporate_master', label: 'Corporate master agreement' },
  { value: 'participation', label: 'Participation agreement' },
] as const;

/** The names a contract template may use, as the PDF fills them in. */
export const CONTRACT_VARIABLES: { name: string; label: string; hint?: string }[] = [
  { name: 'company_name', label: 'Company name' },
  { name: 'legal_entity_name', label: 'Legal name', hint: 'if the company has one' },
  { name: 'client_address', label: 'Client address' },
  { name: 'contact_name', label: 'Contact name' },
  { name: 'contact_email', label: 'Contact email' },
  { name: 'contract_number', label: 'Contract number' },
  { name: 'start_date', label: 'Start date' },
  { name: 'end_date', label: 'End date' },
  { name: 'agreement_date', label: 'Agreement date' },
  { name: 'value', label: 'Value', hint: 'with the currency, such as THB 21,000.00' },
  { name: 'value_amount', label: 'Value, number only' },
  { name: 'currency', label: 'Currency' },
  { name: 'duration', label: 'Duration', hint: 'such as 2 years' },
  { name: 'annual_value', label: 'Value per year' },
  { name: 'total_contract_value', label: 'Total value', hint: 'for the whole term' },
  { name: 'total_contract_value_amount', label: 'Total value, number only' },
  { name: 'billing_note', label: 'Billing note', hint: 'only for contracts of several years' },
  { name: 'billing_frequency', label: 'Billing frequency' },
  { name: 'payment_terms', label: 'Payment terms' },
  { name: 'venue_names', label: 'Venue names' },
  { name: 'number_of_zones', label: 'Number of zones' },
  { name: 'zones_table', label: 'Zone table' },
  { name: 'rate_per_zone', label: 'Price per zone' },
  { name: 'soundtrack_price_per_zone', label: 'Soundtrack price per zone', hint: 'add |text for contracts without Soundtrack, such as {{soundtrack_price_per_zone|THB 14,000.00}}' },
  { name: 'beatbreeze_price_per_zone', label: 'Beat Breeze price per zone', hint: 'add |text for contracts without Beat Breeze' },
  { name: 'client_signatory_name', label: 'Client signatory' },
  { name: 'client_signatory_title', label: 'Client signatory title' },
  { name: 'signature_blocks', label: 'Signature blocks' },
];
