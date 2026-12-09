import { useEffect, useRef } from "react";
import { ColorType, CrosshairMode, LineStyle, createChart } from "lightweight-charts";
import { visibleChartLabels } from "../lib/chartLabels.js";

export default function SentinelChart({ model, light = false }) {
  const hostRef = useRef(null);
  const overlayRef = useRef(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host || !model.candles.length) return undefined;
    const css = getComputedStyle(host);
    const token = (name) => css.getPropertyValue(name).trim();
    const size = (name) => parseFloat(token(name));
    const data = model.candles.map((bar) => ({ time:Math.floor(new Date(bar.timestamp).getTime()/1000),
      open:Number(bar.open), high:Number(bar.high), low:Number(bar.low), close:Number(bar.close) }))
      .filter((bar) => Object.values(bar).every(Number.isFinite)).sort((a,b) => a.time-b.time);
    const signal = model.signal;
    const chart = createChart(host, {
      width:host.clientWidth, height:host.clientHeight,
      layout:{ background:{ type:ColorType.Solid, color:token("--chart-bg") }, textColor:token("--tm-muted"),
        fontFamily:token("--tm-mono"), fontSize:size("--font-11"), attributionLogo:false },
      grid:{ vertLines:{color:token("--chart-grid")}, horzLines:{color:token("--chart-grid")} },
      crosshair:{ mode:CrosshairMode.Normal },
      rightPriceScale:{ borderVisible:false, scaleMargins:{top:.12,bottom:.1} },
      timeScale:{ borderVisible:false, timeVisible:true, secondsVisible:false, rightOffset:6 },
      handleScroll:{vertTouchDrag:false}, handleScale:{axisPressedMouseMove:false},
    });
    const series = chart.addCandlestickSeries({
      upColor:token("--tm-up"), downColor:token("--tm-down"), wickUpColor:token("--tm-up"), wickDownColor:token("--tm-down"),
      borderVisible:false, priceLineVisible:false, lastValueVisible:false,
      priceFormat:{type:"price",precision:model.precision,minMove:10 ** -model.precision},
      ...(signal ? {autoscaleInfoProvider:(baseImplementation) => {
        const base = baseImplementation();
        const levels = [signal.entryLow,signal.entryHigh,signal.stop,signal.target1,signal.target2];
        return {...(base || {}),priceRange:{minValue:Math.min(base?.priceRange?.minValue ?? Infinity,...levels),
          maxValue:Math.max(base?.priceRange?.maxValue ?? -Infinity,...levels)}};
      }} : {}),
    });
    series.setData(data);
    const levels = signal ? [
      {id:"stop",price:signal.stop,title:"SL",priority:3,color:token("--tm-down"),style:LineStyle.Solid},
      {id:"target1",price:signal.target1,title:signal.target1===signal.target2 ? "TP1/2" : "TP1",priority:2,color:token("--chart-target"),style:LineStyle.Dashed},
      ...(signal.target1===signal.target2 ? [] : [{id:"target2",price:signal.target2,title:"TP2",priority:1,color:token("--chart-target"),style:LineStyle.Dashed}]),
    ] : [];
    for(const level of model.structure || []) if(!levels.some(existing=>existing.price===level.price)) levels.push({...level,priority:-1,color:token("--tm-soft"),style:LineStyle.Dashed});
    if (data.length) levels.push({id:"current",price:data.at(-1).close,title:"",priority:0,color:token("--tm-muted"),style:LineStyle.Dotted});
    for (const level of levels) level.line = series.createPriceLine({price:level.price,title:level.title,color:level.color,
      axisLabelColor:level.color,axisLabelTextColor:token("--chart-label-ink"),axisLabelVisible:true,lineWidth:1,lineStyle:level.style});

    let band;
    if (signal) {
      band = document.createElement("div");
      band.className = "sentinel-entry-zone";
      const label = document.createElement("span");
      label.textContent = `ENTRY ${signal.entryLabel}`;
      band.appendChild(label);
      overlayRef.current?.appendChild(band);
    }
    const positionLabels = () => {
      if (band) {
        const top = series.priceToCoordinate(signal.entryHigh), bottom = series.priceToCoordinate(signal.entryLow);
        band.style.display = top === null || bottom === null ? "none" : "block";
        if (top !== null && bottom !== null) {
          band.style.top = `${Math.min(top,bottom)}px`;
          band.style.height = `${Math.max(size("--space-1"),Math.abs(bottom-top))}px`;
          band.style.right = `${chart.priceScale("right").width()+size("--space-2")}px`;
        }
      }
      const visible = visibleChartLabels([
        ...(signal ? [{id:"entry",coordinate:series.priceToCoordinate(signal.entryHigh),priority:4}] : []),
        ...levels.map((level) => ({...level,coordinate:series.priceToCoordinate(level.price)})),
      ],size("--chart-tag-gap"));
      for (const level of levels) level.line.applyOptions({axisLabelVisible:visible.has(level.id),title:visible.has(level.id) ? level.title : ""});
    };
    chart.timeScale().fitContent();
    const frame = requestAnimationFrame(positionLabels);
    chart.timeScale().subscribeVisibleLogicalRangeChange(positionLabels);
    const observer = new ResizeObserver(() => {
      chart.applyOptions({width:host.clientWidth,height:host.clientHeight});
      positionLabels();
    });
    observer.observe(host);
    return () => { cancelAnimationFrame(frame); observer.disconnect(); chart.timeScale().unsubscribeVisibleLogicalRangeChange(positionLabels); band?.remove(); chart.remove(); };
  },[model,light]);

  return <div className="sentinel-live-chart" role="region" aria-label="Asset candlestick chart">
    <div className="sentinel-chart-host" ref={hostRef} />
    <div className="sentinel-chart-overlay" ref={overlayRef} aria-hidden="true" />
    {model.demo ? <span className="sentinel-chart-sample">Sample data</span> : null}
  </div>;
}
