import { useEffect, useRef } from "react";
import { ColorType, CrosshairMode, LineStyle, createChart } from "lightweight-charts";

function chartCandles(candles) {
  return candles
    .map((candle) => ({
      time: Math.floor(new Date(candle.timestamp).getTime() / 1000),
      open: Number(candle.open),
      high: Number(candle.high),
      low: Number(candle.low),
      close: Number(candle.close),
    }))
    .filter((candle) => Number.isFinite(candle.time) && Number.isFinite(candle.close))
    .sort((a, b) => a.time - b.time);
}

export default function ForexPairChart({ snapshot, light = false, signal = null, pricePrecision = null }) {
  const hostRef = useRef(null);
  const overlayRef = useRef(null);

  useEffect(() => {
    if (!hostRef.current || !snapshot?.candles?.length) return undefined;
    const chart = createChart(hostRef.current, {
      width: hostRef.current.clientWidth,
      height: hostRef.current.clientHeight,
      layout: {
        background: { type: ColorType.Solid, color: light ? "#f8fafa" : "#090b0d" },
        textColor: light ? "#657176" : "#778087",
        fontFamily: "Inter, ui-sans-serif, system-ui, sans-serif",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: light ? "rgba(20,30,35,.055)" : "rgba(255,255,255,.035)" },
        horzLines: { color: light ? "rgba(20,30,35,.055)" : "rgba(255,255,255,.035)" },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.1, bottom: 0.12 } },
      timeScale: { borderVisible: false, timeVisible: true, secondsVisible: false, rightOffset: 6 },
      handleScroll: { vertTouchDrag: false },
      handleScale: { axisPressedMouseMove: false },
    });
    const candles = chart.addCandlestickSeries({
      upColor: "#3ddc97",
      downColor: "#ff646d",
      borderVisible: false,
      wickUpColor: "#3ddc97",
      wickDownColor: "#ff646d",
      priceLineVisible: true,
      lastValueVisible: true,
      ...(Number.isInteger(pricePrecision) && pricePrecision >= 0 && pricePrecision <= 12 ? {
        priceFormat: { type:"price", precision:pricePrecision, minMove:10 ** -pricePrecision },
      } : {}),
      ...(signal ? { autoscaleInfoProvider: (baseImplementation) => {
        const base = baseImplementation();
        const prices = [signal.entryLow, signal.entryHigh, signal.stop, signal.target1, signal.target2];
        return { ...(base || {}), priceRange: {
          minValue: Math.min(base?.priceRange?.minValue ?? Infinity, ...prices),
          maxValue: Math.max(base?.priceRange?.maxValue ?? -Infinity, ...prices),
        } };
      } } : {}),
    });
    candles.setData(chartCandles(snapshot.candles));

    const levels = snapshot.levels || {};
    const addLine = (price, color, title, style = LineStyle.Dashed, width = 1) => {
      if (!Number.isFinite(Number(price))) return;
      candles.createPriceLine({
        price: Number(price), color, lineWidth: width, lineStyle: style,
        axisLabelVisible: true, title,
      });
    };
    addLine(levels.confirmation, "#9ba4aa", "CONF", LineStyle.Dashed);
    addLine(levels.retest, "#6f7a80", "RETEST", LineStyle.Dotted);
    addLine(levels.invalidation, "#ff646d", "INVALID", LineStyle.Solid);
    addLine(levels.target_1, "#5dd9cf", "TP1", LineStyle.Dashed);
    addLine(levels.target_2, "#5dd9cf", "TP2", LineStyle.Dashed);
    if (signal) {
      addLine(signal.entryLow, "#20a477", "ENTRY LOW", LineStyle.Dotted);
      addLine(signal.entryHigh, "#20a477", "ENTRY HIGH", LineStyle.Dotted);
      addLine(signal.stop, "#e05260", "STOP", LineStyle.Solid, 2);
      addLine(signal.target1, "#159caa", "TP1", LineStyle.Dashed);
      addLine(signal.target2, "#159caa", "TP2", LineStyle.Dashed);
    }

    const zoneElements = [];
    if (signal) {
      const element = document.createElement("div");
      element.className = "sentinel-entry-zone";
      const label = document.createElement("span");
      label.textContent = "ENTRY ZONE";
      element.appendChild(label);
      overlayRef.current?.appendChild(element);
      zoneElements.push({ element, zone:{ high:signal.entryHigh, low:signal.entryLow } });
    }
    [
      ...(snapshot.buy_zones || []).map((zone) => ({ ...zone, side: "buy" })),
      ...(snapshot.sell_zones || []).map((zone) => ({ ...zone, side: "sell" })),
    ].forEach((zone) => {
      const element = document.createElement("div");
      element.className = `forex-chart-zone ${zone.side}`;
      element.innerHTML = `<span>${zone.side === "buy" ? "BUY" : "SELL"} ZONE · ${String(zone.state).replaceAll("_", " ")}</span>`;
      overlayRef.current?.appendChild(element);
      zoneElements.push({ element, zone });
    });

    const positionZones = () => {
      zoneElements.forEach(({ element, zone }) => {
        const top = candles.priceToCoordinate(Number(zone.high));
        const bottom = candles.priceToCoordinate(Number(zone.low));
        if (top == null || bottom == null) {
          element.style.display = "none";
          return;
        }
        element.style.display = "block";
        element.style.top = `${Math.min(top, bottom)}px`;
        element.style.height = `${Math.max(6, Math.abs(bottom - top))}px`;
      });
    };
    chart.timeScale().fitContent();
    const frame = window.requestAnimationFrame(positionZones);
    chart.timeScale().subscribeVisibleLogicalRangeChange(positionZones);
    const resize = () => {
      if (!hostRef.current) return;
      chart.applyOptions({ width: hostRef.current.clientWidth, height: hostRef.current.clientHeight });
      positionZones();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(hostRef.current);

    return () => {
      window.cancelAnimationFrame(frame);
      observer.disconnect();
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(positionZones);
      zoneElements.forEach(({ element }) => element.remove());
      chart.remove();
    };
  }, [light, snapshot, signal, pricePrecision]);

  return (
    <div className="forex-live-chart">
      <div className="forex-chart-host" ref={hostRef} />
      <div className="forex-chart-overlay" ref={overlayRef} aria-hidden="true" />
      {signal ? <span className="sentinel-chart-signal">{signal.demo ? "Demo · " : ""}Long setup · {signal.timeframe}</span> : null}
    </div>
  );
}
