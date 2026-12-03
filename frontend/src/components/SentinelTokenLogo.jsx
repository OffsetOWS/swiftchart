import { useState } from "react";
import InstrumentLogo from "./InstrumentLogo.jsx";
export default function SentinelTokenLogo({asset,preview=false}) {
  const [failed,setFailed]=useState("");
  const known={So11111111111111111111111111111111111111112:"SOL",cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij:"BTC"};
  const symbol=known[asset.mint] || (preview ? asset.symbol : null);
  if(symbol) return <InstrumentLogo symbol={symbol} marketType="crypto" size={28}/>;
  const logo=/^https:\/\/(?:coin-images\.coingecko\.com|assets\.coingecko\.com|assets\.geckoterminal\.com)\//.test(asset.logo_url || "") ? asset.logo_url : "";
  return logo && failed!==logo ? <img className="sentinel-token-image" src={logo} alt="" loading="lazy" referrerPolicy="no-referrer" onError={()=>setFailed(logo)}/> : <span className="sentinel-token-mark" aria-hidden="true">{String(asset.symbol||"?").slice(0,2)}</span>;
}
