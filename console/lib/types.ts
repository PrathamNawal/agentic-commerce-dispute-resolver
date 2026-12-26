export type Role = 'viewer' | 'reviewer' | 'admin';
export type CaseState = 'queued' | 'running' | 'awaiting_review' | 'approved' | 'rejected' | 'refunding' | 'closed' | 'failed';
export type Decision = 'refund' | 'replace' | 'deny';
export type Level = 'shadow' | 'suggest' | 'assist' | 'auto';

export interface Me { sub: string; name: string; role: Role }
export interface CaseSummary {
  id: string; external_id: string; source: string; state: CaseState; merchant: string; item: string; amount_usd: number;
  suggested_decision: Decision | null; rules_fired: string[]; reason: string | null;
  created_at: string; updated_at: string; version: number;
}
export interface CaseEvent { seq: number; at: string; type: string; data: Record<string, unknown> }
export interface CaseDetail extends CaseSummary {
  record: {
    id: string; buyer_agent: string; merchant: string;
    transaction: { item: string; amount_usd: number; purchased_at: string };
    agent_action_log: string[]; dispute_reason: string;
  };
  suggestion: { decision: Decision | null; amount_usd: number | null; rationale: string | null; buyer_response_draft: string | null; hidden: boolean } | null;
  risk: { score: number; note: string } | null;
  human_decision: Record<string, unknown> | null;
  refund: Record<string, unknown> | null;
  order: { left_usd: number | null; other_cases: { id: string; external_id: string; state: CaseState; refund_usd: number }[] } | null;
  events: CaseEvent[];
  agent_mode: string;
}
export interface Settings { automation_level: Level; kill_switch: boolean; version: number }
export interface AuditEntry { seq: number; at: string; actor: string; action: string; case_id: string | null; data: Record<string, unknown>; hash: string }
export interface DecisionBody { action: 'approve' | 'edit' | 'reject'; decision?: Decision; amount_usd?: number; note?: string; version: number }
