// A blank contract term is unknown. Zero only counts when the operator enters it.
export const terms = {price:"售价",cost:"货品成本",ship:"履约运费",other:"其他固定费用",fee:"平台费率 %",commission:"达人佣金率 %"};

export function unitEconomics(inputs) {
  if (Object.keys(terms).some(key=>inputs[key]==null || inputs[key]==="" ||
      !Number.isFinite(Number(inputs[key])) || Number(inputs[key])<0)) return null;
  const fixed = Number(inputs.cost)+Number(inputs.ship)+Number(inputs.other);
  const rate = (Number(inputs.fee)+Number(inputs.commission))/100;
  const profit = inputs.price*(1-rate)-fixed;
  return {profit, fixed, rate};
}
