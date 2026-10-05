/** CTR-001 entity kinds, in the order the search rail presents them. */
export const KIND_ORDER: readonly string[] = [
  "Company",
  "Person",
  "Address",
  "RegistrationId",
  "Jurisdiction",
  "CompanyGroup",
  "BankAccount",
  "PhoneNumber",
  "RiskTopic",
];

/**
 * DOM-002 relationship categories, in the order the canvas filter presents them. The API serves
 * this value on every edge as `predicate_category`; it is never derived client-side.
 */
export const CATEGORY_ORDER: readonly string[] = [
  "Parents",
  "Ownership, Control & Organizational Structure",
  "Leadership & Management",
  "Facilitation & Support",
  "Business Associates",
  "Financial Relationships",
  "Contact Information",
  "Activities",
  "Transactions",
];
