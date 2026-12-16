// shared look of the risk curves: the two alarm thresholds, drawn and named
export const riskThresholds = {
  silent: true, symbol: "none", lineStyle: { color: "#c4321f", opacity: 0.5 },
  data: [{ yAxis: 48, label: { formatter: "orta 48" } }, { yAxis: 60, label: { formatter: "kritik 60" } }],
};
export const dayMonth = (d: string) => `${d.slice(8, 10)}.${d.slice(5, 7)}`;
