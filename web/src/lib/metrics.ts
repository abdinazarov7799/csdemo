// Uzbek labels + short definitions for the deep metrics (full definitions: server/docs/metrics.md).

export interface MetricDef {
  key: string;
  label: string;
  title: string;
  unit?: "ms" | "deg" | "%" | "s" | "$" | "m" | "";
  /** true when a lower value is better */
  lowerBetter?: boolean;
  digits?: number;
}

export interface MetricGroup {
  title: string;
  note?: string;
  items: MetricDef[];
}

export const METRIC_GROUPS: MetricGroup[] = [
  {
    title: "Nishonga olish",
    note: "Ko'rish momenti o'yinning \"spotted\" belgisidan taxminan aniqlanadi (aniqligi ~0.25 s), shuning uchun bu qiymatlar taxminiy.",
    items: [
      { key: "ttd_ms", label: "Zarargacha vaqt", title: "Raqibni birinchi ko'rgandan unga birinchi zarar yetkazguncha vaqt (mediana, 1 s dan kam holatlar)", unit: "ms", lowerBetter: true, digits: 0 },
      { key: "crosshair_placement_deg", label: "Pritsel joylashuvi", title: "Raqib ko'ringan paytda pritsel bilan raqib boshi orasidagi burchak (mediana)", unit: "deg", lowerBetter: true, digits: 1 },
      { key: "preaim_pct", label: "Preaim", title: "Raqib ko'ringanda pritsel 5 daraja ichida bo'lgan duellar ulushi", unit: "%", digits: 0 },
      { key: "reaction_ms", label: "Reaksiya vaqti", title: "Ko'rgandan keyin pritsel raqib tomon 2 daraja siljiguncha yoki birinchi o'q uzilguncha vaqt (mediana)", unit: "ms", lowerBetter: true, digits: 0 },
      { key: "counter_strafe_pct", label: "Counter-strafe", title: "Avtomatlardan raqib ko'rinib turganda tezlik maksimalning 34% idan past bo'lgan o'qlar ulushi (cho'kkalab otilganlar hisobga olinmaydi)", unit: "%", digits: 0 },
      { key: "first_shot_acc_pct", label: "Birinchi o'q aniqligi", title: "Seriyadagi birinchi o'qlarning (oldingisidan kamida 0.4 s keyin) tegish ulushi", unit: "%", digits: 0 },
      { key: "spray_acc_pct", label: "Spray aniqligi", title: "Avtomatlardan 3+ o'qli seriyalarda 2-o'qdan boshlab tegish ulushi", unit: "%", digits: 0 },
      { key: "accuracy_spotted_pct", label: "Aniqlik (raqib ko'ringanda)", title: "Raqib ko'rinib turganda uzilgan o'qlarning tegish ulushi", unit: "%", digits: 0 },
      { key: "accuracy_pct", label: "Umumiy aniqlik", title: "Barcha o'qlarning tegish ulushi", unit: "%", digits: 0 },
      { key: "head_acc_pct", label: "Boshga aniqlik", title: "Tekkan o'qlardan boshga tekkanlari (AWP hisobga olinmaydi)", unit: "%", digits: 0 },
    ],
  },
  {
    title: "Granatalar",
    items: [
      { key: "flashes_thrown", label: "Flash otildi", title: "Otilgan flashbanglar soni", digits: 0 },
      { key: "enemies_flashed_per_flash", label: "Ko'r qilingan raqib / flash", title: "1.1 s dan ko'p ko'r bo'lgan raqiblar soni / flash", digits: 2 },
      { key: "avg_blind_time_s", label: "O'rtacha ko'rlik", title: "Har flashda eng uzoq ko'r bo'lgan raqib vaqti, o'rtacha", unit: "s", digits: 2 },
      { key: "teammates_flashed_per_flash", label: "O'zinikini ko'r qildi / flash", title: "1.1 s dan ko'p ko'r bo'lgan jamoadoshlar (o'zi ham) / flash", lowerBetter: true, digits: 2 },
      { key: "flash_kills", label: "Flashdan keyingi kill", title: "Flash ta'sirida ko'r bo'lib turgan raqib o'ldirilgan holatlar", digits: 0 },
      { key: "he_damage_per_he", label: "HE zarari / HE", title: "Raqiblarga HE zarari / otilgan HE", digits: 1 },
      { key: "molotov_damage", label: "Molotov zarari", title: "Molotov/incendiary bilan raqiblarga yetkazilgan zarar", digits: 0 },
      { key: "smokes_thrown", label: "Smoke otildi", title: "Otilgan tutun granatalari soni", digits: 0 },
      { key: "ct_smokes_stopped_push_pct", label: "Hujumni to'xtatgan smoke (CT)", title: "CT smoke'lari: tutun davomida 800 birlik ichida raqib bo'lgan ulush", unit: "%", digits: 0 },
      { key: "unused_util_on_death", label: "O'limda ishlatilmagan granata", title: "O'lganda qo'lda qolgan granatalar qiymati, o'rtacha", unit: "$", lowerBetter: true, digits: 0 },
    ],
  },
  {
    title: "Duellar va trade",
    items: [
      { key: "opening_win_pct", label: "Ochilish duellari", title: "Raunddagi birinchi duelda g'alaba ulushi", unit: "%", digits: 0 },
      { key: "opening_attempts", label: "Ochilish urinishlari", title: "Raunddagi birinchi duelda ishtirok soni", digits: 0 },
      { key: "entry_success_pct", label: "Entry muvaffaqiyati (T)", title: "T tomonda birinchi duelda g'alaba ulushi", unit: "%", digits: 0 },
      { key: "trade_kill_pct", label: "Trade kill", title: "Yaqindagi (1500 birlik) jamoadosh o'ldirilganda 5 s ichida qotilni o'ldirish ulushi", unit: "%", digits: 0 },
      { key: "trade_kill_attempts_pct", label: "Trade urinish", title: "Shunday holatlarda qotilga zarar yetkazish ulushi", unit: "%", digits: 0 },
      { key: "traded_death_pct", label: "Trade qilingan o'lim", title: "Yaqinda jamoadosh bo'lgan o'limlardan 5 s ichida qasos olinganlari", unit: "%", digits: 0 },
      { key: "time_alive_per_round_s", label: "Raunddagi tirik vaqt", title: "Freeze tugagandan o'limgacha (yoki raund oxirigacha), o'rtacha", unit: "s", digits: 0 },
      { key: "avg_kill_distance_m", label: "Kill masofasi", title: "Kill'larning o'rtacha masofasi", unit: "m", digits: 1 },
    ],
  },
  {
    title: "Iqtisod",
    items: [
      { key: "avg_equip_value", label: "O'rtacha jihoz qiymati", title: "Freeze tugagandan 5 s keyingi jihoz qiymati, o'rtacha", unit: "$", digits: 0 },
      { key: "win_pct_full", label: "Full buy g'alaba", title: "Jamoa to'liq sotib olgan raundlarda g'alaba ulushi", unit: "%", digits: 0 },
      { key: "win_pct_force", label: "Force buy g'alaba", title: "Force/yarim xarid raundlarida g'alaba ulushi", unit: "%", digits: 0 },
      { key: "win_pct_eco", label: "Eco g'alaba", title: "Eco raundlarda g'alaba ulushi", unit: "%", digits: 0 },
      { key: "win_pct_pistol", label: "Pistol raund g'alaba", title: "Pistol raundlarda g'alaba ulushi", unit: "%", digits: 0 },
    ],
  },
];

export const ALL_METRICS: MetricDef[] = METRIC_GROUPS.flatMap((g) => g.items);

export function fmtMetric(v: number | null | undefined, d: MetricDef): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const n = v.toFixed(d.digits ?? 1);
  switch (d.unit) {
    case "ms":
      return `${n} ms`;
    case "deg":
      return `${n}°`;
    case "%":
      return `${n}%`;
    case "s":
      return `${n} s`;
    case "$":
      return `$${n}`;
    case "m":
      return `${n} m`;
    default:
      return n;
  }
}

export const BUY_LABEL: Record<string, string> = {
  pistol: "Pistol",
  eco: "Eco",
  force: "Force",
  full: "Full buy",
};
