/** Which table columns give way on small screens, so that the row's status and menu stay in view. */
export const hideOnPhone = { display: { xs: 'none', sm: 'table-cell' } };
/** For 13 inch laptops, where the menu on the left leaves about 920 pixels for the table. */
export const hideOnLaptop = { '@media (max-width: 1399.95px)': { display: 'none' } };
/** A line in the first cell that stands in for the columns hidden on a phone. */
export const phoneOnly = { display: { xs: 'block', sm: 'none' }, overflowWrap: 'anywhere' };
