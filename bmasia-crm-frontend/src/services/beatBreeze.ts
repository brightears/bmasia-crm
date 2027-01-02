import { authApi } from './authService';

/** Accounts as Beat Breeze reports them, and the clients they are linked to (server: beat_breeze_link/api.py). */

export type BeatBreezeView = 'signups' | 'unlinked' | 'differences' | 'linked';

export interface BeatBreezeStatus {
  enabled: boolean;
  completed_at?: string | null;
  stale?: boolean;
  /** Agents read the page; only people link accounts. */
  can_decide?: boolean;
  counts?: Record<BeatBreezeView | 'only_in_crm', number>;
}

export interface NamedRecord {
  id: string;
  name: string;
}

export interface CrmTerm {
  number: string;
  status: string;
  starts_on: string;
  ends_on: string | null;
}

export interface BeatBreezeDifference {
  kind: string;
  level: 'high' | 'medium' | 'low';
  text: string;
}

export interface CrmSide {
  companies: NamedRecord[];
  contract: CrmTerm | null;
  pending: CrmTerm | null;
  other_contracts: number;
  zones: number | null;
  zones_source: string;
  shared_with: number;
  product_unsure: boolean;
  differences: BeatBreezeDifference[];
}

export interface BeatBreezeAccount {
  id: string;
  name: string;
  origin_label: string;
  is_self_signup: boolean;
  country: string;
  owner_name: string;
  owner_email: string;
  signed_up_at: string;
  state: string;
  plan: string;
  ends_on: string | null;
  music_stops_on: string | null;
  zones_allowed: number | null;
  zones_set_up: number;
  crm: CrmSide | null;
  suggestions: (NamedRecord & { why: string })[];
}

export interface BeatBreezeChange {
  id: string;
  kind: string;
  summary: string;
  occurred_at: string;
  account: NamedRecord;
  companies: NamedRecord[];
}

export interface OnlyInCrm extends NamedRecord {
  contract_number: string;
  ends_on: string | null;
}

export interface Paged<T> {
  count: number;
  results: T[];
}

type PageParams = { page: number; page_size: number };

export const getBeatBreezeStatus = async (): Promise<BeatBreezeStatus> => (await authApi.get('/beat-breeze/status/')).data;

export const getBeatBreezeAccounts = async (
  view: BeatBreezeView,
  params: PageParams & { search?: string }
): Promise<Paged<BeatBreezeAccount>> => (await authApi.get('/beat-breeze/accounts/', { params: { view, ...params } })).data;

export const getBeatBreezeChanges = async (params: PageParams): Promise<Paged<BeatBreezeChange>> =>
  (await authApi.get('/beat-breeze/changes/', { params })).data;

export const getOnlyInCrm = async (params: PageParams): Promise<Paged<OnlyInCrm>> =>
  (await authApi.get('/beat-breeze/only-in-crm/', { params })).data;

export const linkBeatBreezeAccount = async (id: string, company: string): Promise<BeatBreezeAccount> =>
  (await authApi.post(`/beat-breeze/accounts/${id}/link/`, { company })).data;

export const unlinkBeatBreezeAccount = async (id: string, company: string): Promise<BeatBreezeAccount> =>
  (await authApi.delete(`/beat-breeze/accounts/${id}/link/`, { data: { company } })).data;

export const createClientFromBeatBreeze = async (id: string, name: string): Promise<BeatBreezeAccount> =>
  (await authApi.post(`/beat-breeze/accounts/${id}/create-client/`, { name })).data;
