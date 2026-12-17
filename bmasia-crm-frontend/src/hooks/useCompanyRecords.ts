import { useEffect, useState } from 'react';
import ApiService from '../services/api';
import { ApiResponse, Contact, Contract, Opportunity } from '../types';
import { logApiError } from '../utils/logApiError';

export interface CompanyRecords {
  contacts: Contact;
  contracts: Contract;
  opportunities: Opportunity;
}
export type CompanyRecordKind = keyof CompanyRecords;

const load = (kind: CompanyRecordKind, company: string): Promise<ApiResponse<any>> => {
  const params = { company, page_size: 1000 }; // 1000 is the most the API returns
  if (kind === 'contacts') return ApiService.getContacts(params);
  if (kind === 'contracts') return ApiService.getContracts(params);
  return ApiService.getOpportunities(params);
};

/**
 * One company's contacts, contracts or opportunities, to fill a dropdown. A form keeps and shows its stored
 * value whatever this returns: the list can be loading, failed or without that record.
 */
export function useCompanyRecords<K extends CompanyRecordKind>(kind: K, companyId: string | undefined) {
  const [answer, setAnswer] = useState<{ companyId: string; records: CompanyRecords[K][]; failed: boolean }>();

  useEffect(() => {
    if (!companyId) return;
    let current = true;
    load(kind, companyId)
      .then((response) => {
        if (current) setAnswer({ companyId, records: response.results, failed: false });
      })
      .catch((err) => {
        if (!current) return;
        logApiError(`Failed to load the company's ${kind}:`, err);
        setAnswer({ companyId, records: [], failed: true });
      });
    return () => { current = false; };
  }, [kind, companyId]);

  const own = companyId && answer?.companyId === companyId ? answer : undefined;
  return { records: own?.records ?? [], loading: !!companyId && !own, failed: !!own?.failed };
}
