// Montage selection ("savat"): kills picked in the kill feed or on a player profile, in montage order.
// Kept in localStorage so the selection survives navigation between matches and pages.
import { useSyncExternalStore } from "react";
import { DEFAULT_EFFECTS, type Effects } from "../api/montage";

export interface BasketItem {
  key: string; // match:tick:attacker:victim
  kill_id?: number | null; // Kill row id (kill search); the match kill feed has none (server matches by tick)
  match_id: number;
  map: string;
  tickrate: number;
  round: number;
  tick: number;
  attacker_steamid: string;
  attacker_name: string;
  victim_steamid: string | null;
  victim_name: string | null;
  weapon: string;
  headshot: boolean;
  effects: Effects;
}

const KEY = "csdemo.montage.basket.v1";
const listeners = new Set<() => void>();
let items: BasketItem[] = load();

function load(): BasketItem[] {
  try {
    const raw = localStorage.getItem(KEY);
    const v = raw ? (JSON.parse(raw) as BasketItem[]) : [];
    return Array.isArray(v) ? v.map((x) => ({ ...x, effects: { ...DEFAULT_EFFECTS, ...x.effects } })) : [];
  } catch {
    return [];
  }
}

function save(next: BasketItem[]) {
  items = next;
  try {
    localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    /* private mode etc. */
  }
  listeners.forEach((l) => l());
}

if (typeof window !== "undefined") {
  window.addEventListener("storage", (e) => {
    if (e.key === KEY) {
      items = load();
      listeners.forEach((l) => l());
    }
  });
}

export const killKey = (k: { match_id: number; tick: number; attacker_steamid: string | null; victim_steamid: string | null }) =>
  `${k.match_id}:${k.tick}:${k.attacker_steamid ?? ""}:${k.victim_steamid ?? ""}`;

export const basket = {
  get: () => items,
  has: (key: string) => items.some((i) => i.key === key),
  toggle(item: Omit<BasketItem, "effects"> & { effects?: Effects }) {
    if (items.some((i) => i.key === item.key)) save(items.filter((i) => i.key !== item.key));
    else save([...items, { ...item, effects: item.effects ?? { ...DEFAULT_EFFECTS } }]);
  },
  addMany(list: (Omit<BasketItem, "effects"> & { effects?: Effects })[]) {
    const have = new Set(items.map((i) => i.key));
    save([...items, ...list.filter((i) => !have.has(i.key)).map((i) => ({ ...i, effects: i.effects ?? { ...DEFAULT_EFFECTS } }))]);
  },
  remove: (key: string) => save(items.filter((i) => i.key !== key)),
  move(from: number, to: number) {
    if (from === to || from < 0 || to < 0 || from >= items.length || to >= items.length) return;
    const next = [...items];
    const [it] = next.splice(from, 1);
    next.splice(to, 0, it);
    save(next);
  },
  setEffects: (key: string, effects: Effects) => save(items.map((i) => (i.key === key ? { ...i, effects } : i))),
  setAllEffects: (patch: Partial<Effects>) => save(items.map((i) => ({ ...i, effects: { ...i.effects, ...patch } }))),
  sortChronological: () =>
    save([...items].sort((a, b) => a.match_id - b.match_id || a.tick - b.tick)),
  clear: () => save([]),
  subscribe(l: () => void) {
    listeners.add(l);
    return () => listeners.delete(l);
  },
};

export function useBasket(): BasketItem[] {
  return useSyncExternalStore(basket.subscribe, basket.get, basket.get);
}
