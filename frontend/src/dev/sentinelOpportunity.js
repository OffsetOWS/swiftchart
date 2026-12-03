// Isolated synthetic regression candles evaluated by the existing strategy.
// Imported only by the development-only preview; never part of a live feed.
import fixture from './sentinelResearchFixture.json';
export function createOpportunityPreview() { return JSON.parse(JSON.stringify(fixture)); }
