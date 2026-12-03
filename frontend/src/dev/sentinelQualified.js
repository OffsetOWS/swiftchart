// Layout-editing fixture only. Never imported into the production build.
import strategyFixture from "./sentinelResearchFixture.json";

// Change these values to edit the qualified-asset preview.
export const QUALIFIED_DEMO = {
  symbol:"DEMO", name:"Sentinel Demo Coin",
  price_usd:60.6, price_change_24h:4.82,
  liquidity_usd:4200000, volume_24h_usd:8600000,
  market_cap_usd:92000000, fdv_usd:118000000,
  transactions_24h:18640, pool_age_days:365,
};

export function createQualifiedPreview() {
  const asset=JSON.parse(JSON.stringify(strategyFixture.assets[0]));
  Object.assign(asset,QUALIFIED_DEMO,{
    demo:true,demo_scenario:"qualified",pool_address:"demo-primary-pool",
    qualification_reasons:["Simulated completed qualification for layout review."],
    security:{status:"provider_reported",honeypot:false,holder_count:14820,top_10_percentage:18.6,holders_updated_at:asset.updated_at},
    qualification_history:[{event:"discovered",state:"WATCHLIST",assessed_at:Date.parse(asset.updated_at)/1000-86400,reasons:[]},
      {event:"promoted",state:"ESTABLISHED",assessed_at:Date.parse(asset.updated_at)/1000,reasons:[]}].reverse(),
  });
  asset.market_research={
    source:"Fictional demo",updated_at:asset.updated_at,primary_pool:asset.pool_address,
    token_volume_usd:{h24:11200000},token_total_reserve_usd:6100000,
    pools:[{address:asset.pool_address,name:"DEMO / SOL",dex:"Demo DEX",token_side:"base",liquidity_usd:4200000,
      price_change_percentage:{h1:1.24,h6:2.68,h24:4.82},volume_usd:{h1:620000,h6:2400000,h24:8600000},
      transactions:{h24:{buys:10820,sells:7820,buyers:2480,sellers:1920,unique_traders:3260}}},
      {address:"demo-secondary-pool",name:"DEMO / USDC",dex:"Demo DEX",liquidity_usd:1900000}],
  };
  asset.qualification_explanation={
    qualified:true,stale:false,updated_at:asset.updated_at,title:"Why DEMO qualified · Demo",
    intro:"Fictional qualification for layout review.",blockers:[],
    checks:[
      {title:"Available liquidity",status:"passed",observed:asset.liquidity_usd,required:2000000},
      {title:"24-hour trading volume",status:"passed",observed:asset.volume_24h_usd,required:1000000},
      {title:"Market capitalization",status:"passed",observed:asset.market_cap_usd,required:50000000},
      {title:"Pool history",status:"passed",observed:asset.pool_age_days,required:180},
      {title:"Recent buying and selling",status:"passed",observed:asset.transactions_24h},
      {title:"Consistency over time",status:"passed"},
      {title:"Chart history",status:"passed"},
      {title:"Trading restrictions",status:"passed",required_for_qualification:false},
      {title:"Technical scan eligibility",status:"passed",required_for_qualification:false},
    ],
  };
  for(const analysis of asset.analysis || []) {
    analysis.setup_status="confirmed";
    const research=analysis.research;
    if(research) research.symbol=asset.symbol;
  }
  for(const frame of asset.intelligence?.frames || []) {
    frame.symbol=asset.symbol;
    for(const candidate of frame.candidates || []) {
      for(const section of candidate.thesis.sections || []) {
        if(section.text) section.text=section.text.replaceAll("TEST",asset.symbol);
      }
    }
  }
  return {assets:[asset],refreshing:false,error:null,updated_at:asset.updated_at};
}
