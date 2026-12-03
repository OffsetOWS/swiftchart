// Present only recorded strategy evidence. This layer does not calculate signals.
export function tradeReasonParagraphs(candidate) {
  const sections=candidate.thesis?.sections || [];
  const text=title=>sections.find(section=>section.title===title)?.text?.trim() || "";
  const sentences=value=>value.split(/(?<=[.!?])\s+(?=[A-Z])/u);
  const first=(value,count)=>sentences(value).slice(0,count).join(" ");
  const risks=sections.find(section=>section.title==="Conflicting evidence and risks");
  const riskText=risks?.text || risks?.items?.join(" ") || "";
  return [
    [text("Market context").replace("The trigger observations below provide the available detail on price structure.","").trim(),text("Why this trade?")].filter(Boolean).join(" "),
    [text("Entry reasoning"),first(text("Stop-loss reasoning"),1),first(text("Target reasoning"),2)].filter(Boolean).join(" "),
    [riskText,text("Analyst conclusion").split(" The principal recorded risk is:")[0]].filter(Boolean).join(" "),
  ].filter(Boolean).map(paragraph=>paragraph.replaceAll("The engine", "The strategy").replaceAll("the engine", "the strategy"));
}

export function recordedInvalidation(candidate) {
  return candidate.thesis?.sections?.find(section=>section.title==="Invalidation")?.text || candidate.idea?.invalid_condition || "Invalidation conditions were not recorded.";
}
