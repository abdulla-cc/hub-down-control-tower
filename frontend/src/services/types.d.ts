export type DataState = 'ready' | 'demo' | 'empty' | 'loading' | 'error';

export interface ServiceResult<T> {
  state: DataState;
  data: T | null;
  message?: string;
}

export interface TowerEmail {
  id: string;
  hour: number;
  sender: string;
  subject: string;
  body: string;
  category: string;
  trust: string;
  reason: string;
  interpretation: 'demo' | 'unprocessed';
  entities: string[];
  event?: string;
  action?: string;
}

export interface TowerAction {
  id: string;
  title: string;
  availableAt: number;
  status: string;
  approval: number;
  decision?: 'Accepted' | 'Rejected' | null;
  sources: string[];
}

export interface NetworkNotice {
  source: string;
  type: 'hub' | 'cancel';
  from: number;
  to: number;
  published: number;
  hub?: string;
  factor?: number;
  origin?: string;
  dest?: string;
  mode?: 'air' | 'road';
}

export interface ShipmentRecord {
  id: string;
  account: string;
  weight: string;
  sources: string[];
}

export interface ShipmentPlan {
  shipmentId: string;
  route: string[];
  eta: string;
  calculatedAt: string;
}

export interface AskAnswer {
  text: string;
  sources: string[];
}

export interface PolicySnapshot {
  received: boolean;
  active: boolean;
  approvalState: string;
  freeRequests: number;
  excessRequestCost: number;
  missingApprovalCost: number;
  dgRoadBanStarts: number;
  dgRoadBanEnds: number;
  perishableSpoilsAfterHours: number;
  freeStorageHours: number;
  storageCostPerKgHour: number;
  source: string;
}

export interface ProcessingResult {
  steps: Array<[title: string, explanation: string, source: string]>;
  title: string;
  action: string;
  securityNote?: string;
}

// Screen-facing contract. Current demo methods are synchronous. A later API
// integration will need async loading at this boundary, while retaining the
// result shapes and explicit loading/error/ready states.
export interface TowerService {
  mode: 'demo' | 'api';
  start: number;
  loadEmails(): TowerEmail[];
  stageRawEmail(item: { id?: string; file?: string; raw: string }, index?: number): TowerEmail;
  getActions(hour: number, decisions: Record<string, string>): TowerAction[];
  getPolicy(hour: number, decisions: Record<string, string>): PolicySnapshot;
  getAnswer(question: string, policy: PolicySnapshot): AskAnswer;
  getProcessing(email: TowerEmail, decisions: Record<string, string>): ServiceResult<ProcessingResult>;
  getShipment(id: string): ServiceResult<ShipmentRecord>;
  getShipmentPlan(id: string): ServiceResult<ShipmentPlan>;
  getImpact(hour: number): ServiceResult<unknown>;
}
