/** The most records the API gives at a time. */
export const MAX_PAGE_SIZE = 1000;

/** Every record of a list, for pages that count, filter or choose from all of them. */
export const loadAll = async <T,>(
  getPage: (params: { page: number; page_size: number }) => Promise<{ results?: T[]; count?: number }>
): Promise<T[]> => {
  const all: T[] = [];
  for (let page = 1; ; page += 1) {
    const response = await getPage({ page, page_size: MAX_PAGE_SIZE });
    const results = response.results || [];
    all.push(...results);
    if (results.length === 0 || all.length >= (response.count ?? 0)) return all;
  }
};
