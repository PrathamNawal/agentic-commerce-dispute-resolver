// Mock cases. Records come from the dev split of data/disputes.json, with only the fields the API accepts.
// Suggestions, rules and risk scores below are written by hand, not taken from any answer key.
import { readFileSync } from 'node:fs';

const disputes = JSON.parse(readFileSync(new URL('../../data/disputes.json', import.meta.url), 'utf8'));
const FIELDS = ['id', 'buyer_agent', 'merchant', 'transaction', 'agent_action_log', 'dispute_reason'];

const REASONS = {
  safety: 'The product may be dangerous',
  amount: 'The amount is over $200',
  unclear_fault: 'It is unclear who is at fault',
  undisclosed_term: 'The buyer was not told about a term before the purchase',
  policy_escalates: 'The policy itself calls for human review',
};

// id, state, rules, suggested decision, fault, policy, rationale, risk
const SPECS = [
  ['D-030', 'awaiting_review', ['safety'], 'replace', 'merchant_error', 'Merchant error: replace or refund at no cost to the buyer', 'The merchant confirmed the fault and has stock.', 0.12],
  ['D-004', 'awaiting_review', [], 'refund', 'agent_error', 'Agent broke an explicit instruction: refund the charge', 'The price rose past the limit the buyer set and the agent did not stop the renewal.', 0.21],
  ['D-008', 'awaiting_review', ['amount'], 'replace', 'merchant_error', 'Wrong item shipped: send the item that was ordered', 'The warehouse shipped a large frame instead of a medium.', 0.34],
  ['D-026', 'awaiting_review', ['unclear_fault'], 'deny', 'unclear', 'Missing contents: needs evidence of where the loss happened', 'The pickup weight was normal and nothing shows the box was empty.', 0.71],
  ['D-029', 'awaiting_review', ['undisclosed_term'], 'refund', 'disclosure_failure', 'Fees must be shown before purchase', 'The fee was in the listing data but the buyer never saw it.', 0.28],
  ['D-017', 'running', [], 'replace', 'merchant_error', 'Missing parts: send the parts', 'The packing list shows the runners were left out.', 0.08],
  ['D-024', 'failed', [], null, 'buyer_remorse', null, null, null],
  ['D-002', 'closed', [], 'refund', 'agent_error', 'Duplicate charge: refund the second payment', 'The agent bought the same item twice.', 0.05],
  ['D-003', 'awaiting_review', ['policy_escalates', 'undisclosed_term'], 'refund', 'disclosure_failure', 'Final-sale terms must be surfaced before purchase', 'The agent had the final-sale term and did not show it.', 0.46],
];

export function buildCases() {
  return SPECS.map(([externalId, state, rules, decision, fault, policy, rationale, score], index) => {
    const source = disputes.find((d) => d.id === externalId && d.split === 'dev');
    const record = Object.fromEntries(FIELDS.map((k) => [k, source[k]]));
    const { item, amount_usd } = record.transaction;
    const at = (s) => new Date(Date.UTC(2026, 11, 26, 9, index, s)).toISOString();
    const amount = decision === 'refund' ? amount_usd : null;
    const suggestion = decision && { decision, amount_usd: amount, rationale, buyer_response_draft: 'We have looked at your dispute and will update you shortly.', hidden: false };
    const output = (step, value) => ({ type: 'step_finished', data: { step, output: value } });
    const steps = [
      { type: 'step_started', data: { step: 'intake' } },
      output('intake', { fault_hypothesis: fault, safety_risk: rules.includes('safety'), summary: record.dispute_reason, key_facts: record.agent_action_log.slice(1) }),
      output('policy', { applicable_policy: policy, policy_source: 'Platform handbook', supports_resolution: decision, confidence: 'high' }),
      output('resolution', suggestion),
    ];
    const rest = {
      rules_fired: rules,
      reason: rules.map((r) => REASONS[r]).join('; ') || null,
      suggested_decision: decision,
      suggestion,
      risk: score === null ? null : { score, note: 'Trained on made-up data. Advice only.' },
    };
    const running = state === 'running';
    const played = running ? 1 : state === 'failed' ? 1 : steps.length;
    const events = [{ type: 'queued', data: {} }, ...steps.slice(0, played)];
    if (state === 'failed') events.push({ type: 'failed', data: { message: 'The policy lookup timed out.' } });
    if (rules.length) events.push({ type: 'escalated', data: { rules_fired: rules, reason: rest.reason } });
    return {
      id: `c_${externalId.slice(2)}`, external_id: externalId, source: 'demo', state, merchant: record.merchant, item, amount_usd,
      created_at: at(0), updated_at: at(9), version: 3, record,
      ...(running ? { rules_fired: [], reason: null, suggested_decision: null, suggestion: null, risk: null } : rest),
      final: rest,
      pending: running ? steps.slice(played) : [],
      events: events.map((e, i) => ({ seq: i + 1, at: at(i), ...e })),
      human_decision: null,
      refund: state === 'closed' ? { status: 'sent', amount_usd, provider: 'sandbox' } : null,
    };
  });
}
