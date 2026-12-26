import type { CaseState, Decision, Level } from './types';

/** The service sends no amount for some cases (rule amount_unknown). */
export const money = (n: number | null) => typeof n === 'number' ? n.toLocaleString('en-US', { style: 'currency', currency: 'USD' }) : 'amount unknown';
export const when = (iso: string) => new Date(iso).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' });
export const plain = (s: string) => (s.charAt(0).toUpperCase() + s.slice(1)).replace(/_/g, ' ');

export const STATES: Record<CaseState, string> = {
  queued: 'Queued', running: 'Agents working', awaiting_review: 'Needs review', approved: 'Approved',
  rejected: 'Rejected', refunding: 'Refunding', closed: 'Closed', failed: 'Failed',
};

const RULES: Record<string, string> = {
  safety: 'The product may be dangerous.',
  amount: 'The purchase is over $200.',
  amount_unknown: 'The purchase amount is missing or invalid.',
  bad_refund_amount: 'The suggested refund does not fit the purchase.',
  unclear_fault: 'It is unclear who is at fault.',
  undisclosed_term: 'The buyer was not told about a term before buying.',
  low_confidence: 'The agents are unsure which policy applies.',
  policy_escalates: 'The policy says a person must decide.',
  same_order: 'There is another complaint about this order.',
  model_flag: 'The agents asked for a person to check.',
};

export function whyReview(rules: string[], hidden = false): string[] {
  // This one rule describes the suggestion itself, so it waits with it in shadow level.
  if (hidden) rules = rules.filter((r) => r !== 'bad_refund_amount');
  return rules.length ? rules.map((r) => RULES[r] ?? `${plain(r)}.`) : ['Current settings send this case to a person.'];
}

export const DECISIONS: Record<Decision, string> = { refund: 'Refund', replace: 'Replacement', deny: 'Turn down' };

export const LEVELS: Record<Level, [string, string]> = {
  shadow: ['Shadow', 'Agents suggest in secret; you see it after deciding. No refund is sent.'],
  suggest: ['Suggest', 'Every case waits for a person, with the suggestion shown.'],
  assist: ['Assist', 'Cases with no warning and no refund close by themselves; the rest wait.'],
  auto: ['Auto', 'Cases with no warning complete by themselves, refunds included.'],
};

/** One sentence on what a decision will do, shown before the person commits to it. */
export function outcome(decision: Decision, amount: number, killSwitch: boolean, level: Level): string {
  if (decision === 'replace') return 'Approves a replacement. No money moves.';
  if (decision === 'deny') return 'Turns down the dispute. No money moves.';
  if (killSwitch) return `Records a ${money(amount)} refund. It is not sent while the kill switch is on.`;
  if (level === 'shadow') return `Records a ${money(amount)} refund. Nothing is sent in shadow level.`;
  return `Sends a ${money(amount)} refund.`;
}
