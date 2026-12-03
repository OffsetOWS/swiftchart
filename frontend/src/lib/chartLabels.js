/* Presentation only: hide colliding labels without changing any signal prices. */
export function visibleChartLabels(labels, minimumGap) {
  const positioned = labels.filter((label) => typeof label.coordinate === "number" && Number.isFinite(label.coordinate));
  positioned.sort((a,b) => b.priority-a.priority);
  const accepted = [];
  for (const label of positioned) {
    if (accepted.every((other) => Math.abs(label.coordinate-other.coordinate) >= minimumGap)) accepted.push(label);
  }
  return new Set(accepted.map((label) => label.id));
}
