import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Link,
  NavLink,
  Route,
  Routes,
  useLocation,
  useParams,
} from "react-router-dom";
import { api } from "./api";
import type {
  Bar,
  Candidate,
  Detail,
  Opportunity,
  PaperTrade,
  Signal,
  TradePlan,
} from "./types";
import { Icon } from "./design-system/Icon";
import { cachedRequest, readCached } from "./read-cache";

const trNumber = (n: number | null | undefined, d = 2) =>
  n == null || !Number.isFinite(Number(n)) ? "—" : new Intl.NumberFormat("tr-TR", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  }).format(n);
const trDate = (v: string | null | undefined) =>
  v && Number.isFinite(Date.parse(v))
    ? new Intl.DateTimeFormat("tr-TR", {
      dateStyle: "short",
      timeStyle: "short",
      timeZone: "Europe/Istanbul",
      }).format(new Date(v))
    : "Veri yok";
const labels: Record<string, string> = {
  VERY_STRONG_CANDIDATE: "Çok Güçlü Aday",
  STRONG_CANDIDATE: "Güçlü Aday",
  CANDIDATE: "Aday",
  WATCH: "İzle",
  NO_SIGNAL: "Sinyal Yok",
  GIRIS_BEKLENIYOR: "Alım İçin Bekle",
  GIRIS_BOLGESINDE: "Uygun Alım Bölgesinde",
  BREAKOUT_ONAYI: "Kırılım Gerçekleşti",
  KACMIS_KOVALAMA: "Geç Kalındı - Alma",
  GECERSIZ: "İşlem Uygun Değil",
  HEALTHY: "Çalışıyor",
  RESEARCH_ONLY: "Araştırma Verisi",
  CLOSED: "Piyasa Kapalı",
  OPEN: "Piyasa Açık",
  IDLE: "Bekliyor",
  UNKNOWN: "Bilinmiyor",
  DEGRADED: "Sorunlu",
  OUTCOME_PENDING: "Sonucu bekleniyor",
  PARTIALLY_LABELED: "Kısmen sonuçlandı",
  FULLY_LABELED: "Sonuçlandı",
  WAITING_ENTRY: "Alım bölgesi bekleniyor",
  NO_ENTRY: "Alım gerçekleşmedi",
  ENTRY_ACTIVE: "İşlem aktif",
  STOPPED: "Stop oldu",
  H1_ACTIVE: "H1 görüldü · takipte",
  H2_ACTIVE: "H2 görüldü · takipte",
  H3_REACHED: "H3 gerçekleşti",
  EXPIRED_H0: "Süre doldu · hedef yok",
  EXPIRED_H1: "Süre doldu · H1",
  EXPIRED_H2: "Süre doldu · H2",
  PLAN_UNAVAILABLE: "Eski plan · doğrulanamaz",
  MODEL_READY: "Model hazır",
  RUNNING: "Çalışma sürüyor",
  UNHEALTHY: "Hata",
  STALE: "Eski veri",
  DELAYED: "Gecikmeli",
  PENDING: "Sonuç henüz işlenmedi",
  UNVERIFIABLE: "Doğrulanamıyor",
  NO: "Doğrulanmadı",
  INSUFFICIENT: "Yetersiz kanıt",
  MODEL_DEGRADED: "Model başarımı yetersiz",
  SHADOW: "Araştırma modu",
  PENDING_NEXT_BAR: "Sonraki tamamlanmış fiyat barı bekleniyor",
  ENTRY_AWARE_LOGISTIC: "Giriş duyarlı olasılık modeli",
};
const trLabel = (v: string | null | undefined) =>
  labels[v || ""] || v?.replaceAll("_", " ") || "Veri yok";
const planLabel = (plan?: TradePlan) => {
  if (!plan) return "İşlem Uygun Değil";
  if (plan.stale && !plan.market_closed)
    return "Güncel veri yok — plan uygulanabilir değil";
  if (!plan.stale && !plan.market_closed) return trLabel(plan.status);
  const prefix = "Son tamamlanmış veriye göre";
  return (
    {
      BREAKOUT_ONAYI: `${prefix} kırılım`,
      GIRIS_BOLGESINDE: `${prefix} alım bölgesinde`,
      KACMIS_KOVALAMA: `${prefix} giriş bölgesi aşılmış`,
      GIRIS_BEKLENIYOR: "Yeni alım koşulu bekleniyor",
      GECERSIZ: "İşlem Uygun Değil",
    }[plan.status] || trLabel(plan.status)
  );
};
const sameSnapshot = (candidateTimestamp?: string, planTimestamp?: string) =>
  !candidateTimestamp ||
  (!!planTimestamp && Date.parse(candidateTimestamp) === Date.parse(planTimestamp));
const nav = [
  ["/", "radar", "Radar"],
  ["/tracking", "tracking", "Takip"],
  ["/history", "history", "Geçmiş"],
  ["/analysis", "analysis", "Analiz"],
  ["/system", "system", "Sistem"],
];

const tourSteps = [
  [
    "BIST Radar’a hoş geldiniz",
    "Doğrulanmamış araştırma verileriyle çalışan açıklanabilir karar-destek ve paper trading ürünüdür.",
  ],
  [
    "Radar ekranı",
    "Tamamlanmış barlardan çıkan güçlü adayları, veri yaşını ve piyasa bağlamını tek yerde gösterir.",
  ],
  [
    "Radar puanı",
    "0–100 bileşik puandır; yüksek puan otomatik alım emri değildir.",
  ],
  [
    "Sinyaller",
    "Geçmiş adayları, skor gelişimini ve sonuç etiketlerinin durumunu izlersiniz.",
  ],
  [
    "İşlem planı",
    "Tek al fiyatı yerine giriş bölgesi, breakout, stop ve hedefleri birlikte değerlendirin.",
  ],
  [
    "Paper Portföy",
    "Gerçek emir olmadan sanal işlemleri ve gerçekleşen performansı gösterir.",
  ],
  [
    "Analiz",
    "Skor grupları ve sinyal sonuçlarını örneklem büyüklüğüyle birlikte inceler.",
  ],
  [
    "Shadow Intelligence",
    "ML yalnız diagnostic tahmin üretir; Radar, risk veya işlem kararını değiştiremez.",
  ],
  [
    "Sistem",
    "Provider, API, veritabanı, worker ve outcome tracker sağlığını gösterir.",
  ],
  [
    "Research / Paper Only",
    "Bu sistem yatırım tavsiyesi değildir. Gecikmeli veriyle gerçek emir göndermez.",
  ],
];

type LoadOptions = { retryDelays?: number[]; cacheKey?: string; refreshMs?: number };

function useLoad<T>(
  load: (signal?: AbortSignal) => Promise<T>,
  deps: unknown[] = [],
  options: LoadOptions = {},
) {
  const cacheKey = options.cacheKey;
  const initial = useRef(cacheKey ? readCached<T>(cacheKey) : undefined);
  const [data, setData] = useState<T | undefined>(() => initial.current?.data);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(!initial.current);
  const [refreshing, setRefreshing] = useState(Boolean(initial.current));
  const [retrying, setRetrying] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const supersede = useRef(false);
  const retryDelays = options.retryDelays || [];
  useEffect(() => {
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    const cached = cacheKey ? readCached<T>(cacheKey) : undefined;
    setData(cached?.data);
    setLoading(!cached);
    setRefreshing(Boolean(cached));
    setRetrying(false);
    setError("");
    const run = () => {
      const request = cacheKey
        ? cachedRequest(cacheKey, (signal) => load(signal), supersede.current).then((entry) => entry.data)
        : load();
      supersede.current = false;
      request.then((x) => {
          if (!live) return;
          setData(x);
          setError("");
          setLoading(false);
          setRefreshing(false);
          setRetrying(false);
        })
        .catch(() => {
          if (!live) return;
          const delay = retryDelays[attempt++];
          if (delay != null) {
            setRetrying(true);
            timer = setTimeout(run, delay);
          }
          else {
            setError("Veri servisine ulaşılamıyor");
            setLoading(false);
            setRefreshing(false);
            setRetrying(false);
          }
        });
    };
    run();
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
    };
    // Custom hook callers define the reload boundary explicitly.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, reloadKey]);
  const reload = useCallback(() => setReloadKey((x) => x + 1), []);
  useEffect(() => {
    if (!options.refreshMs) return;
    const refresh = () => { if (document.visibilityState === "visible") reload(); };
    const timer = setInterval(refresh, options.refreshMs);
    window.addEventListener("focus", refresh);
    return () => { clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [options.refreshMs, reload]);
  const reloadLatest = useCallback(() => {
    supersede.current = true;
    setReloadKey((x) => x + 1);
  }, []);
  return {
    data, error, loading, refreshing, retrying,
    reload,
    reloadLatest,
  };
}
const badge = (c: string) =>
  c.includes("VERY")
    ? "positive"
    : c.includes("STRONG")
      ? "blue"
      : c === "CANDIDATE"
        ? "amber"
        : "neutral";
const planTone = (s: string) =>
  s === "GECERSIZ" || s === "KACMIS_KOVALAMA"
    ? "danger"
    : s === "BREAKOUT_ONAYI" || s === "GIRIS_BOLGESINDE"
      ? "positive"
      : "blue";

function Shell() {
  const [tour, setTour] = useState(
    () => localStorage.getItem("bist-radar-tour-seen") !== "1",
  );
  return (
    <div className="shell">
      <aside className="desktop-sidebar">
        <Brand />
        <Navigation />
        <button className="help" onClick={() => setTour(true)}>
          ⓘ Yardım / Rehber
        </button>
        <div className="legal">
          RESEARCH / PAPER ONLY
          <br />
          Yatırım tavsiyesi değildir.
        </div>
      </aside>
      <main>
        <AdaptiveDecisionCard />
        <AdaptiveAnalytics />
        <Routes>
          <Route path="/" element={<Radar />} />
          <Route path="/symbol/:symbol" element={<Stock />} />
          <Route path="/tracking" element={<Tracking />} />
          <Route path="/history" element={<Signals />} />
          <Route path="/signals" element={<Signals />} />
          <Route path="/portfolio" element={<Tracking />} />
          <Route path="/analysis" element={<Analysis />} />
          <Route path="/system" element={<System />} />
        </Routes>
      </main>
      <Bottom />
      <button
        className="floating-help"
        aria-label="Rehberi aç"
        onClick={() => setTour(true)}
      >
        ?
      </button>
      {tour && (
        <Tour
          onClose={() => {
            localStorage.setItem("bist-radar-tour-seen", "1");
            setTour(false);
          }}
        />
      )}
    </div>
  );
}

function AdaptiveDecisionCard() {
  const location = useLocation();
  const match = location.pathname.match(/^\/symbol\/([^/]+)$/);
  const symbol = match?.[1] || "";
  const result = useLoad(
    () => (symbol ? api.adaptive(symbol) : Promise.reject()),
    [symbol],
    symbol ? { cacheKey: `adaptive:${symbol}` } : {},
  );
  if (!symbol || !result.data) return null;
  const d = result.data,
    action = d.action as Record<string, unknown> | undefined,
    events = Array.isArray(d.events)
      ? (d.events as Record<string, unknown>[])
      : [],
    plans = Array.isArray(d.plans)
      ? (d.plans as Record<string, unknown>[])
      : [],
    latest = plans.at(-1)?.plan as Record<string, unknown> | undefined,
    targets = Array.isArray(latest?.targets)
      ? (latest.targets as Record<string, unknown>[])
      : [];
  return (
    <section className="adaptive-card">
      <div className="adaptive-head">
        <div>
          <span className="eyebrow">ŞU ANKİ DURUM</span>
          <h2>{trLabel(String(action?.action || d.state))}</h2>
          <p>
            {Array.isArray(action?.reason)
              ? action.reason.join(" · ")
              : trLabel(String(d.state))}
          </p>
        </div>
        <div className={`health health-${String(d.health).toLowerCase()}`}>
          <small>Setup sağlığı</small>
          <b>{String(d.health)}</b>
        </div>
      </div>
      <div className="adaptive-levels">
        <Metric
          label="Alım"
          value={
            latest
              ? `${trNumber(Number(latest.entry_zone_low))}–${trNumber(Number(latest.entry_zone_high))}`
              : "—"
          }
        />
        <Metric
          label="Aktif stop"
          value={
            d.active_stop == null
              ? latest
                ? trNumber(Number(latest.stop_price))
                : "—"
              : trNumber(Number(d.active_stop))
          }
          tone="stop"
        />
        {targets.map((target, i) => (
          <Metric
            key={i}
            label={`H${i + 1}`}
            value={trNumber(Number(target.price))}
            tone="target"
          />
        ))}
        <Metric
          label="Plan geçerliliği"
          value={`${String((d.config as Record<string, unknown>)?.entry_ttl_bars || "—")} bar`}
        />
      </div>
      <div className="action-meta">
        <span>Geçerli: {trDate(String(action?.valid_until || ""))}</span>
        <span>
          Sonraki inceleme: {trDate(String(action?.next_review || ""))}
        </span>
        <span>Policy: {String(d.policy_version)}</span>
      </div>
      <details className="adaptive-timeline">
        <summary>Karar geçmişi · {events.length} olay</summary>
        {events.map((event) => (
          <div key={String(event.sequence)}>
            <time>{trDate(String(event.event_time))}</time>
            <b>{trLabel(String(event.event_type))}</b>
            <span>{trLabel(String(event.state_to))}</span>
          </div>
        ))}
      </details>
    </section>
  );
}

function AdaptiveAnalytics() {
  const location = useLocation();
  const enabled = location.pathname === "/analysis";
  const result = useLoad(
    () => (enabled ? api.adaptiveAnalytics() : Promise.reject()),
    [enabled],
    enabled ? { cacheKey: "analysis-adaptive" } : {},
  );
  if (!enabled || !result.data) return null;
  const d = result.data;
  const outcomes = (d.outcomes || {}) as Record<string, unknown>;
  return (
    <section className="panel adaptive-analytics">
      <div className="panelhead">
        <div>
          <span className="eyebrow">ADAPTIVE CHALLENGER</span>
          <h2>Setup ve işlem yaşam döngüsü</h2>
        </div>
        <span className="tag blue">{String(d.policy_version)}</span>
      </div>
      <div className="tracking-summary">
        <Metric label="Planlanan" value={Number(d.planned || 0)} />
        <Metric label="Giriş aktive" value={Number(d.entry_activated || 0)} />
        <Metric
          label="Aktivasyon"
          value={
            d.activation_rate == null
              ? "—"
              : `%${trNumber(Number(d.activation_rate) * 100, 1)}`
          }
        />
        <Metric
          label="Beklenen R · maliyet sonrası"
          value={d.expected_r == null ? "Yetersiz veri" : trNumber(Number(d.expected_r), 3)}
        />
        <Metric
          label="Medyan R"
          value={d.median_realized_r == null ? "Yetersiz veri" : trNumber(Number(d.median_realized_r), 3)}
        />
      </div>
      <div className="outcome-chips">
        {Object.entries(outcomes).map(([key, value]) => (
          <span key={key}>{trLabel(key)} · {String(value)}</span>
        ))}
      </div>
    </section>
  );
}
function Brand() {
  return (
    <div className="brand">
      <span className="mark">◎</span>
      <div>
        <b>BIST RADAR</b>
        <small>Research Intelligence</small>
      </div>
    </div>
  );
}
function Navigation() {
  return (
    <nav aria-label="Masaüstü ana navigasyon">
      {nav.map(([to, icon, label]) => (
        <NavLink key={to} to={to} end={to === ("/" as never)}>
          <Icon name={icon} />
          {label}
        </NavLink>
      ))}
    </nav>
  );
}
function Bottom() {
  return (
    <nav className="bottom" aria-label="Mobil ana navigasyon">
      {nav.map(([to, icon, label]) => (
        <NavLink
          key={to}
          to={to}
          end={to === ("/" as never)}
          aria-label={label}
        >
          <Icon name={icon} />
          <small>{label}</small>
        </NavLink>
      ))}
    </nav>
  );
}
function Tour({ onClose }: { onClose: () => void }) {
  const [step, setStep] = useState(0);
  const [title, text] = tourSteps[step];
  return (
    <div
      className="tourback"
      role="dialog"
      aria-modal="true"
      aria-labelledby="tour-title"
    >
      <section className="tour">
        <div className="tourcount">
          {step + 1} / {tourSteps.length}
        </div>
        <h2 id="tour-title">{title}</h2>
        <p>{text}</p>
        <div className="touractions">
          <button onClick={onClose}>Atla</button>
          <button disabled={step === 0} onClick={() => setStep((x) => x - 1)}>
            Geri
          </button>
          <button
            className="primary"
            onClick={() =>
              step === tourSteps.length - 1 ? onClose() : setStep((x) => x + 1)
            }
          >
            {step === tourSteps.length - 1 ? "Tamamla" : "İleri"}
          </button>
        </div>
      </section>
    </div>
  );
}
function Info({ label, text }: { label: string; text: string }) {
  return (
    <span className="info" tabIndex={0} aria-label={`${label}: ${text}`}>
      i<span role="tooltip">{text}</span>
    </span>
  );
}
function State({
  error,
  empty = false,
  text,
}: {
  error?: string;
  empty?: boolean;
  text?: string;
}) {
  if (error) return <div className="state error">⚠ {error}</div>;
  if (empty) return <div className="state">{text || "Henüz veri yok"}</div>;
  return <div className="skeleton" aria-label="Yükleniyor" />;
}
function Header({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <header className="pagehead">
      <div>
        <h1>{title}</h1>
        <p>{subtitle}</p>
      </div>
      <span className="pill">● PAPER MODE</span>
    </header>
  );
}

const radarState = {
  query: "bist-radar-query",
  strength: "bist-radar-strength",
  scroll: "bist-radar-scroll",
  sort: "bist-radar-sort",
};

function Radar() {
  const summary = useLoad(api.summary, [], { cacheKey: "dashboard-summary" });
  const universe = useLoad(api.universe, [], { cacheKey: "universe-summary" });
  const rows = useLoad(api.candidates, [], { cacheKey: "radar-candidates" });
  const opportunities = useLoad((signal) => api.opportunities(signal), [], {
    cacheKey: "radar-opportunities", retryDelays: [1000, 3000],
  });
  const snapshot = useLoad((signal) => api.snapshotStatus(signal), [], {
    cacheKey: "radar-snapshot-status", retryDelays: [1000, 3000],
  });
  const [query, setQuery] = useState(
    () => sessionStorage.getItem(radarState.query) || "",
  );
  const [strength, setStrength] = useState(
    () => sessionStorage.getItem(radarState.strength) || "ALL",
  );
  const [sort, setSort] = useState(() => sessionStorage.getItem(radarState.sort) || "priority");
  const restored = useRef(false);
  useEffect(() => {
    sessionStorage.setItem(radarState.query, query);
  }, [query]);
  useEffect(() => {
    sessionStorage.setItem(radarState.strength, strength);
  }, [strength]);
  useEffect(() => { sessionStorage.setItem(radarState.sort, sort); }, [sort]);
  const reloadSnapshot = snapshot.reload;
  const reloadSummary = summary.reload;
  const reloadUniverse = universe.reload;
  const reloadOpportunityLatest = opportunities.reloadLatest;
  const latestOpportunitySnapshot = useRef(opportunities.data?.snapshot_id);
  useEffect(() => { latestOpportunitySnapshot.current = opportunities.data?.snapshot_id; }, [opportunities.data?.snapshot_id]);
  useEffect(() => {
    const check = () => {
      if (document.visibilityState !== "visible") return;
      reloadSnapshot(); reloadSummary(); reloadUniverse(); reloadOpportunityLatest();
    };
    const timer = setInterval(check, snapshot.data?.market_open ? 60_000 : 5 * 60_000);
    const foreground = () => { if (document.visibilityState === "visible") check(); };
    document.addEventListener("visibilitychange", foreground);
    window.addEventListener("focus", foreground);
    window.addEventListener("online", foreground);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", foreground);
      window.removeEventListener("focus", foreground);
      window.removeEventListener("online", foreground);
    };
  }, [snapshot.data?.market_open, reloadSnapshot, reloadSummary, reloadUniverse, reloadOpportunityLatest]);
  useEffect(() => {
    if (snapshot.data?.snapshot_id && latestOpportunitySnapshot.current &&
        snapshot.data.snapshot_id !== latestOpportunitySnapshot.current) reloadOpportunityLatest();
  }, [snapshot.data?.snapshot_id, reloadOpportunityLatest]);
  useEffect(() => {
    if (restored.current || !summary.data || !rows.data) return;
    restored.current = true;
    const top = Number(sessionStorage.getItem(radarState.scroll) || 0);
    if (top > 0)
      requestAnimationFrame(() =>
        requestAnimationFrame(() =>
          window.scrollTo({ top, behavior: "instant" }),
        ),
      );
  }, [summary.data, rows.data]);
  const coherentRows = opportunities.data?.opportunities.map((x) => x.candidate);
  const displayRows = coherentRows || rows.data;
  const planMap = useMemo(() => Object.fromEntries(
    (opportunities.data?.opportunities || []).filter((x) => x.plan).map((x) => [x.candidate.symbol, x.plan!]),
  ), [opportunities.data]);
  const filtered = useMemo(
    () => {
      const result = [...(displayRows || [])]
        .filter((x) => x.symbol.includes(query.toUpperCase()))
        .filter(
          (x) =>
            strength === "ALL" ||
            (strength === "BIST100" && x.bist100_member) ||
            x.classification === strength,
        );
      return result.sort((a, b) => {
        if (sort === "radar") return b.radar_score - a.radar_score;
        if (sort === "rvol") return b.rvol - a.rvol;
        if (sort === "momentum") return b.early_momentum_score - a.early_momentum_score;
        if (sort === "newest") return Date.parse(b.timestamp) - Date.parse(a.timestamp);
        if (sort === "rr" && opportunities.data) return (planMap[b.symbol]?.risk_reward || 0) - (planMap[a.symbol]?.risk_reward || 0);
        if (sort === "distance") return Math.abs(a.breakout_distance) - Math.abs(b.breakout_distance);
        if (sort === "priority" && !opportunities.data) return 0;
        const priorities: Record<string, number> = {BREAKOUT_ONAYI: 0, GIRIS_BOLGESINDE: 1, GIRIS_BEKLENIYOR: 2, KACMIS_KOVALAMA: 3, GECERSIZ: 4};
        return (priorities[planMap[a.symbol]?.status] ?? 5) - (priorities[planMap[b.symbol]?.status] ?? 5) || b.radar_score - a.radar_score || a.symbol.localeCompare(b.symbol);
      });
    },
    [displayRows, query, strength, sort, planMap, opportunities.data],
  );
  if (!summary.data) return <State error={summary.error} />;
  const s = summary.data;
  const displayedFreshness = snapshot.data?.snapshot_id === opportunities.data?.snapshot_id
    ? snapshot.data?.freshness || s.freshness : s.freshness;
  return (
    <>
      <Header
        title="Radar"
        subtitle="BIST Tüm taranıyor · gün içi momentum ve aday görünümü"
      />
      <div className={`fresh ${displayedFreshness.state.toLowerCase()}`}>
        <b>{displayedFreshness.label}</b>
        <span>
          {s.provider} · {trDate(opportunities.data?.data_timestamp || s.data_timestamp)}
        </span>
      </div>
      <div className="read-status" aria-live="polite">
        {opportunities.retrying ? "↻ Bağlantı yeniden deneniyor" : opportunities.refreshing ? "↻ Güncelleniyor" : opportunities.error || snapshot.error || summary.error ? "⚠ Bağlantı sorunu — son alınan veri" : displayedFreshness.label}
        <button onClick={() => { snapshot.reload(); opportunities.reload(); summary.reload(); universe.reload(); rows.reload(); }} disabled={opportunities.refreshing}>↻ Yenile</button>
      </div>
      <div className="warning">
        Yahoo/yfinance verileri araştırma amaçlı ve doğrulanmamış kaynaktır.{" "}
        <b>PAPER MODE</b>
      </div>
      <section className="universe-strip">
        <b>BIST Tüm Evreni</b>
        <span>
          {universe.data?.actually_scanned == null
            ? "Kapsam hesaplanıyor"
            : `${String(universe.data.actually_scanned)} / ${String(universe.data.total_active_equities ?? "—")} hisse tarandı · %${trNumber(Number(universe.data.scan_coverage_percent))} kapsam`}
        </span>
      </section>
      <section className="metrics">
        {[
          ["Çok Güçlü", "VERY_STRONG_CANDIDATE"],
          ["Güçlü", "STRONG_CANDIDATE"],
          ["Aday", "CANDIDATE"],
          ["İzlenen", "WATCH"],
          ["Bekleyen Sonuç", "PENDING_OUTCOMES"],
        ].map(([label, key]) => (
          <article key={key}>
            <small>{label}</small>
            <strong>{s.counts[key] ?? 0}</strong>
          </article>
        ))}
      </section>
      <section className="panel">
        <div className="panelhead">
          <div>
            <h2>
              Öne Çıkan Adaylar{" "}
              <Info
                label="Radar puanı"
                text="0–100 bileşik karar-destek puanıdır; otomatik alım değildir."
              />
            </h2>
            <p>{opportunities.data ? "Aksiyon önceliğine göre karar listesi" : "Planlar hazır olana kadar Radar sırası korunuyor"}</p>
          </div>
          <input
            aria-label="Sembol ara"
            placeholder="Sembol ara"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <label className="sort-control">Sırala
          <select aria-label="Radar sıralaması" value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="priority">Önem</option><option value="radar">Radar</option><option value="rvol">RVOL</option>
            <option value="momentum">Momentum</option><option value="rr">Risk / Getiri</option><option value="newest">En Yeni</option>
            <option value="distance">Kırılıma uzaklık</option>
          </select>
        </label>
        <div
          className="tabs universe-filters"
          role="group"
          aria-label="Radar filtresi"
        >
          {[
            ["ALL", "BIST Tüm"],
            ["BIST100", "BIST 100"],
            ["VERY_STRONG_CANDIDATE", "Çok Güçlü"],
            ["STRONG_CANDIDATE", "Güçlü"],
            ["CANDIDATE", "Aday"],
            ["WATCH", "Takipte"],
          ].map(([key, label]) => (
            <button
              key={key}
              className={strength === key ? "active" : ""}
              onClick={() => setStrength(key)}
            >
              {label}
            </button>
          ))}
        </div>
        {!displayRows ? (
          <State error={opportunities.error || rows.error} />
        ) : filtered.length ? (
          <CandidateList
            rows={filtered}
            plans={planMap}
            planState={opportunities.error && !opportunities.data ? "error" : opportunities.loading ? "loading" : "ready"}
          />
        ) : (
          <State empty />
        )}
      </section>
    </>
  );
}

function CandidateList({
  rows,
  plans = {},
  planState,
}: {
  rows: Candidate[];
  plans?: Record<string, TradePlan>;
  planState: "loading" | "ready" | "error";
}) {
  const remember = () =>
    sessionStorage.setItem(radarState.scroll, String(window.scrollY));
  return (
    <>
      <div className="desktop-table">
        <table>
          <thead>
            <tr>
              <th>Sembol</th>
              <th>Radar</th>
              <th>Sınıf</th>
              <th>Fiyat</th>
              <th>
                RVOL{" "}
                <Info
                  label="RVOL"
                  text="Normal işlem hacmine göre mevcut hacim. Kazanç yüzdesi değildir."
                />
              </th>
              <th>Momentum</th>
              <th>Plan</th>
              <th>Veri zamanı</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((x) => (
              <tr key={x.symbol}>
                <td>
                  <Link to={`/symbol/${x.symbol}`} onClick={remember}>
                    <b>{x.symbol}</b>
                  </Link>
                </td>
                <td>
                  <span className="score">{x.radar_score}</span>
                </td>
                <td>
                  <span className={`tag ${badge(x.classification)}`}>
                    {trLabel(x.classification)}
                  </span>
                </td>
                <td>{trNumber(x.price)}</td>
                <td>{trNumber(x.rvol)}x</td>
                <td>{x.early_momentum_score}</td>
                <td>
                  <PlanBadge plan={plans[x.symbol]} state={planState} candidateTimestamp={x.timestamp} />
                </td>
                <td>{trDate(x.timestamp)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mobile-signals">
        {rows.map((x) => {
          const plan = plans[x.symbol];
          return (
            <article className="signal-card" key={x.symbol}>
              <Link
                className="card-link"
                aria-label={`${x.symbol} detayını aç`}
                to={`/symbol/${x.symbol}`}
                onClick={remember}
              >
                <span>
                  <strong>{x.symbol}</strong>
                  <small>{trLabel(x.classification)}</small>
                </span>
                <span
                  className="score"
                  aria-label={`Radar puanı ${x.radar_score}`}
                >
                  {x.radar_score}
                </span>
              </Link>
              <div className="candidate-facts">
                <span>
                  <small>Fiyat</small>
                  <b>{trNumber(x.price)}</b>
                </span>
                <span title="Normal işlem hacmine göre mevcut hacim">
                  <small>RVOL · hacim</small>
                  <b>{trNumber(x.rvol)}x</b>
                </span>
                <span title="Fiyat hareketinin gücü; kazanç yüzdesi değildir">
                  <small>Momentum · fiyat gücü</small>
                  <b>{x.early_momentum_score}</b>
                </span>
              </div>
              <div className="candidate-action"><small>ŞİMDİKİ AKSİYON</small><PlanBadge plan={plan} state={planState} candidateTimestamp={x.timestamp} /></div>
              {planState === "loading" && <PlanLevelSkeleton />}
              {planState === "ready" && !plan && <PlanLevelSkeleton updating />}
              {planState === "error" && <div className="plan-level-error">Plan geçici olarak kullanılamıyor</div>}
              {planState === "ready" && sameSnapshot(x.timestamp, plan?.timestamp) && plan?.entry_zone_low != null && <div className="quick-levels">
                <Metric label="ALIM" value={`${trNumber(plan.entry_zone_low)}–${trNumber(plan.entry_zone_high!)}`} />
                <Metric label="STOP" value={trNumber(plan.stop_price!)} tone="stop" />
                <Metric label="H1" value={plan.targets?.[0] ? trNumber(plan.targets[0].price) : "—"} tone="target" />
              </div>}
              {planState === "ready" && sameSnapshot(x.timestamp, plan?.timestamp) && plan?.entry_zone_low != null && (
                <details>
                  <summary>İşlem planını göster</summary>
                  <dl>
                    <dt>Alım</dt>
                    <dd>
                      {trNumber(plan.entry_zone_low!)}–
                      {trNumber(plan.entry_zone_high!)}
                    </dd>
                    <dt>Stop</dt>
                    <dd>{trNumber(plan.stop_price!)}</dd>
                    {plan.targets?.map((t, i) => (
                      <span className="detail-row" key={t.price}>
                        <dt>Hedef {i + 1}</dt>
                        <dd>{trNumber(t.price)}</dd>
                      </span>
                    ))}
                    <dt>Risk / Getiri</dt>
                    <dd>1 : {trNumber(plan.risk_reward!)}</dd>
                  </dl>
                </details>
              )}
            </article>
          );
        })}
      </div>
    </>
  );
}
function PlanLevelSkeleton({ updating = false }: { updating?: boolean }) {
  return <div className="quick-levels plan-level-skeleton" aria-label={updating ? "Plan güncelleniyor" : "Plan seviyeleri yükleniyor"}>
    {["ALIM", "STOP", "H1"].map((label) => <span key={label}><small>{label}</small><i /></span>)}
  </div>;
}

function PlanBadge({
  plan,
  state = "ready",
  candidateTimestamp,
}: {
  plan?: TradePlan;
  state?: "loading" | "ready" | "error";
  candidateTimestamp?: string;
}) {
  if (state === "loading") return <span className="tag neutral plan-pending">Plan yükleniyor…</span>;
  if (state === "error") return <span className="tag neutral plan-unavailable">Plan verisi alınamadı</span>;
  if (!plan || !sameSnapshot(candidateTimestamp, plan.timestamp))
    return <span className="tag neutral plan-pending">Plan güncelleniyor</span>;
  return plan ? (
    <span className={`tag ${plan.stale || plan.market_closed ? "neutral" : planTone(plan.status)}`}>{planLabel(plan)}</span>
  ) : null;
}

function TradePlanCard({ plan }: { plan: TradePlan }) {
  if (plan.reference_price == null)
    return (
      <section className="panel trade-plan">
        <h2>İşlem Planı</h2>
        <State empty text={plan.explanation[0] || "Henüz yeterli bağlam yok"} />
      </section>
    );
  const targets = plan.targets || [];
  const unavailable = Boolean(plan.stale && !plan.market_closed);
  return (
    <section className="panel trade-plan">
      <div className="panelhead">
        <div>
          <span className="eyebrow">Plan durumu</span>
          <h2>
            İşlem Planı{" "}
            <Info
              label="Giriş bölgesi"
              text="Tek bir anlık fiyat yerine kontrollü alım için izlenen fiyat aralığıdır."
            />
          </h2>
        </div>
        <PlanBadge plan={plan} />
      </div>
      {(plan.stale || plan.market_closed) && (
        <div className="plan-notice">
          <b>
            {unavailable
              ? "Güncel piyasa verisi alınamadığı için bu işlem planı şu anda uygulanabilir değildir."
              : "Piyasa kapalı."}
          </b>
          <span>
            Veri {trNumber(plan.data_age_minutes || 0, 0)} dk eski. Bu plan son
            tamamlanmış araştırma verisine dayanır. Piyasa açıldığında yeniden
            değerlendirilir.
          </span>
        </div>
      )}
      <div className={`plan-primary ${unavailable ? "suppressed" : ""}`}>
        <Metric
          label="Alım"
          value={`${trNumber(plan.entry_zone_low!)} – ${trNumber(plan.entry_zone_high!)}`}
        />
        <Metric
          label="Stop"
          value={`${trNumber(plan.stop_price!)}  ·  -%${trNumber(plan.stop_distance_percent!)}`}
          tone="stop"
        />
        <Metric
          label="Hedef 1"
          value={
            targets[0]
              ? `${trNumber(targets[0].price)}  ·  +%${trNumber(targets[0].return_percent)}`
              : "Veri yok"
          }
          tone="target"
        />
      </div>
      <div className="plan-secondary">
        {targets.slice(1).map((x, i) => (
          <Metric
            key={x.price}
            label={`Hedef ${i + 2}`}
            value={`${trNumber(x.price)}  ·  +%${trNumber(x.return_percent)}`}
            tone="target"
          />
        ))}
        <Metric
          label="Risk / Getiri"
          value={`1 : ${trNumber(plan.risk_reward!)}`}
        />
      </div>
      {plan.risk_reward! < 2 && (
        <div className="warning">Risk/getiri minimum eşiğin altında.</div>
      )}
      <div className="grid2">
        <ul className="reasons">
          {plan.explanation.map((x) => (
            <li key={x}>{x}</li>
          ))}
        </ul>
        {plan.position_sizing && (
          <div className="sizing">
            <h3>
              Önerilen pozisyon boyutu <small>(paper/research)</small>
            </h3>
            <p>
              Varsayılan sermaye:{" "}
              {trNumber(plan.position_sizing.account_equity)} · İzin verilen
              risk: %{trNumber(plan.position_sizing.max_risk_percent)} /{" "}
              {trNumber(plan.position_sizing.allowed_risk_amount)} TL
            </p>
            <strong>
              {plan.position_sizing.estimated_quantity} adet · yaklaşık{" "}
              {trNumber(plan.position_sizing.suggested_position_value)} TL
            </strong>
          </div>
        )}
      </div>
      <div className="plan-disclaimer">
        RESEARCH / PAPER ONLY — Hedefler potansiyel getiridir; garanti veya
        yatırım tavsiyesi değildir.
      </div>
    </section>
  );
}
function Metric({
  label,
  value,
  tone = "",
}: {
  label: string;
  value?: number | string;
  tone?: string;
}) {
  return (
    <div className={`plan-metric ${tone}`}>
      <small>{label}</small>
      <strong>
        {typeof value === "number" ? trNumber(value) : (value ?? "Veri yok")}
      </strong>
    </div>
  );
}

function CandleChart({ bars, plan }: { bars: Bar[]; plan?: TradePlan }) {
  if (!bars.length) return <State empty />;
  const targets = plan?.targets || [],
    levels = [
      plan?.reference_price,
      plan?.entry_zone_low,
      plan?.entry_zone_high,
      plan?.stop_price,
      ...targets.map((x) => x.price),
    ].filter((x): x is number => x != null),
    w = 900,
    h = 320,
    plot = 720,
    min = Math.min(...bars.map((x) => x.low), ...levels),
    max = Math.max(...bars.map((x) => x.high), ...levels),
    pad = (max - min) * 0.08,
    y = (v: number) =>
      22 + ((max + pad - v) / (max - min + pad * 2 || 1)) * (h - 44),
    step = plot / bars.length;
  const label = (name: string, value: number, kind: string) => (
    <g className={`level-label ${kind}`} key={`${name}-${value}`}>
      <rect x={plot + 10} y={y(value) - 11} width="154" height="22" rx="7" />
      <text x={plot + 18} y={y(value) + 4}>
        {name} {trNumber(value)}
      </text>
    </g>
  );
  return (
    <div
      className="chart"
      aria-label="Mum grafiği ve fiyat etiketli işlem planı seviyeleri"
    >
      <svg viewBox={`0 0 ${w} ${h}`} role="img">
        <rect
          className="entry-band"
          x="0"
          y={y(plan?.entry_zone_high || 0)}
          width={plot}
          height={Math.max(
            3,
            y(plan?.entry_zone_low || 0) - y(plan?.entry_zone_high || 0),
          )}
        />
        {bars.map((b, i) => {
          const x = i * step + step / 2,
            up = b.close >= b.open;
          return (
            <g key={b.timestamp} className={up ? "up" : "down"}>
              <line x1={x} y1={y(b.high)} x2={x} y2={y(b.low)} />
              <rect
                x={x - Math.max(1, step * 0.28)}
                y={Math.min(y(b.open), y(b.close))}
                width={Math.max(2, step * 0.56)}
                height={Math.max(1, Math.abs(y(b.open) - y(b.close)))}
              />
            </g>
          );
        })}
        {plan?.reference_price && (
          <>
            <line
              className="referenceline"
              x1="0"
              x2={plot}
              y1={y(plan.reference_price)}
              y2={y(plan.reference_price)}
            />
            {label("Referans", plan.reference_price, "reference")}
          </>
        )}
        {plan?.stop_price && (
          <>
            <line
              className="stopline"
              x1="0"
              x2={plot}
              y1={y(plan.stop_price)}
              y2={y(plan.stop_price)}
            />
            {label("Stop", plan.stop_price, "stop")}
          </>
        )}
        {plan?.entry_zone_low && label("Alım", plan.entry_zone_low, "entry")}
        {targets.map((x, i) => (
          <g key={x.price}>
            <line
              className={`targetline target-${i + 1}`}
              x1="0"
              x2={plot}
              y1={y(x.price)}
              y2={y(x.price)}
            />
            {label(`Hedef ${i + 1}`, x.price, `target target-${i + 1}`)}
          </g>
        ))}
      </svg>
      <div className="chartlegend">
        Grafikte yalnız backend tarafından sağlanan fiyat ve işlem planı
        seviyeleri gösterilir.
      </div>
    </div>
  );
}

function WarmStock({ opportunity }: { opportunity: Opportunity }) {
  const { candidate, plan } = opportunity;
  return <>
    <Header title={candidate.symbol} subtitle="Son Radar görünümü · detay güncelleniyor" />
    <section className="decision-hero warm-detail">
      <div><span className="eyebrow">SON RADAR GÖRÜNÜMÜ</span><h2>{plan ? planLabel(plan) : "Plan güncelleniyor"}</h2><p>Detay verileri arka planda güncelleniyor…</p></div>
      <div className="hero-score"><small>RADAR</small><strong>{candidate.radar_score}</strong><span>{trLabel(candidate.classification)}</span></div>
    </section>
    {plan?.entry_zone_low != null && <div className="quick-levels">
      <Metric label="ALIM" value={`${trNumber(plan.entry_zone_low)}–${trNumber(plan.entry_zone_high!)}`} />
      <Metric label="STOP" value={trNumber(plan.stop_price!)} tone="stop" />
      <Metric label="H1" value={plan.targets?.[0] ? trNumber(plan.targets[0].price) : "—"} tone="target" />
    </div>}
  </>;
}

function Stock() {
  const { symbol = "" } = useParams();
  const warm = readCached<import("./types").OpportunityReadModel>("radar-opportunities")
    ?.data.opportunities.find((item) => item.candidate.symbol === symbol);
  const result = useLoad(() => api.detail(symbol), [symbol], { cacheKey: `symbol-detail:${symbol}` });
  const results = useLoad(() => api.symbolResults(symbol), [symbol], { cacheKey: `symbol-results:${symbol}` });
  const shadow = useLoad(() => api.symbolShadow(symbol), [symbol], { cacheKey: `symbol-shadow:${symbol}` });
  const latestShadow = useLoad(() => api.latestSymbolShadow(symbol), [symbol], { cacheKey: `symbol-latest-shadow:${symbol}` });
  const [tab, setTab] = useState("summary");
  if ((!result.data || result.data.symbol !== symbol) && warm) return <WarmStock opportunity={warm} />;
  if (!result.data || result.data.symbol !== symbol) return <State error={result.error} />;
  const d: Detail = result.data,
    c = d.candidate,
    m = d.universe_metadata;
  return (
    <>
      <Header
        title={d.symbol}
        subtitle="Karar, risk seviyeleri ve setup yaşam döngüsü"
      />
      <section className="decision-hero">
        <div><span className="eyebrow">ŞİMDİKİ KARAR</span><h2>Karar: {planLabel(d.trade_plan)}</h2><p>{d.trade_plan.explanation?.[0] || "Plan bağlamı henüz oluşmadı."}</p></div>
        <div className="hero-score"><small>RADAR</small><strong>{c?.radar_score ?? "—"}</strong><span>{c ? trLabel(c.classification) : "Veri yok"}</span></div>
      </section>
      {result.error && <div className="warning">Bağlantı sorunu — son alınan sembol verisi.</div>}
      <ShadowSecondOpinion data={latestShadow.data} error={latestShadow.error} />
      <div className={`fresh ${d.freshness.state.toLowerCase()}`}>
        {d.freshness.label}
      </div>
      {m && (
        <section className="universe-strip">
          <b>
            {m.universe} · {m.market || "Pay Piyasası"}
          </b>
          <span>
            {m.provider} ·{" "}
            {m.provider_status === "AVAILABLE"
              ? "Veri mevcut"
              : trLabel(m.provider_status)}
          </span>
        </section>
      )}
      <div className="tabs" role="tablist">
        {[
          ["summary", "ÖZET"],
          ["chart", "GRAFİK"],
          ["lifecycle", "YAŞAM DÖNGÜSÜ"],
          ["history", "GEÇMİŞ"],
          ["research", "ARAŞTIRMA"],
        ].map(([key, label]) => (
          <button
            role="tab"
            aria-selected={tab === key}
            className={tab === key ? "active" : ""}
            onClick={() => setTab(key)}
            key={key}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "summary" && (
        <section className="metrics">
          {[
            ["Fiyat", c ? trNumber(c.price) : "Veri yok"],
            ["Radar", c ? `${c.radar_score}/100` : "Veri yok"],
            ["Sınıf", c ? trLabel(c.classification) : "Veri yok"],
            ["RVOL", c ? `${trNumber(c.rvol)}x` : "Veri yok"],
            [
              "Veri Kalitesi",
              c ? `${trNumber(c.data_quality, 0)}/100` : "Veri yok",
            ],
          ].map(([a, b]) => (
            <article key={a}>
              <small>{a}</small>
              <strong className="compact">{b}</strong>
            </article>
          ))}
        </section>
      )}
      {tab === "summary" && <TradePlanCard plan={d.trade_plan} />}{" "}
      {tab === "chart" && (
        <section className="panel">
          <h2>15 Dakikalık Fiyat</h2>
          <CandleChart bars={d.bars} plan={d.trade_plan} />
        </section>
      )}
      {tab === "lifecycle" && (
        <section className="panel">
          <h2>Sinyal Gelişimi</h2>
          {d.progression.length ? (
            <div className="timeline">
              {d.progression.map((x) => (
                <div key={x.signal_id}>
                  <time>{trDate(x.timestamp)}</time>
                  <b>{x.radar_score}</b>
                  <span>{trLabel(x.disposition || x.lifecycle)}</span>
                </div>
              ))}
            </div>
          ) : (
            <State empty />
          )}
        </section>
      )}
      {tab === "history" && (
        <section className="panel">
          <h2>Sonuçlar</h2>
          {!results.data ? <State error={results.error} /> : results.data.length ? (
            <div className="history-list">
              {results.data.map((s) => (
                <SignalHistory key={s.signal_id} signal={s} />
              ))}
            </div>
          ) : (
            <State
              empty
              text="Bu sembol için henüz persisted Radar sinyali yok."
            />
          )}
        </section>
      )}
      {tab === "research" && (
        <section className="panel shadow">
          <h2>
            ARAŞTIRMA / SHADOW{" "}
            <Info
              label="Shadow"
              text="Bu model Radar kararını, riski veya işlemi değiştiremez."
            />
          </h2>
          <div className="method-note"><b>Karara etkisi: YOK</b><span>Bu alan production Radar kararını değiştirmez.</span></div>
          {shadow.data ? (
            <dl>
              <dt>Radar sinyali</dt>
              <dd>{String(shadow.data.observations ?? 0)}</dd>
              <dt>Etiketli gözlem</dt>
              <dd>{String(shadow.data.labeled ?? 0)}</dd>
              <dt>Eğitime uygun</dt>
              <dd>{String(shadow.data.training_eligible ?? 0)}</dd>
              <dt>Model</dt>
              <dd>{String(shadow.data.current_model ?? "Henüz yok")}</dd>
              <dt>Durum</dt>
              <dd>{String(shadow.data.status ?? "Bilinmiyor")}</dd>
              <dt>Neden</dt>
              <dd>
                {Array.isArray(shadow.data.reasons)
                  ? shadow.data.reasons.join(" · ")
                  : "—"}
              </dd>
            </dl>
          ) : (
            <State error={shadow.error} />
          )}
        </section>
      )}
    </>
  );
}

function ShadowSecondOpinion({
  data,
  error,
}: {
  data?: Record<string, unknown>;
  error?: string;
}) {
  const prediction = data?.prediction as Record<string, unknown> | null | undefined;
  const quality = (prediction?.head_quality || {}) as Record<
    string,
    Record<string, unknown>
  >;
  const display = (head: string, key: string) => {
    const value = prediction?.[key];
    if (typeof value !== "number") return "—";
    return quality[head]?.display === "PROBABILITY"
      ? `%${trNumber(value * 100, 1)}`
      : `Skor ${trNumber(value * 100, 0)}/100`;
  };
  const values = [
    ["Alım", "entry", "entry_probability"],
    ["Stop-before-H1", "stop", "stop_probability"],
    ["H1", "h1", "h1_probability"],
    ["H2 | H1", "h2", "h2_probability"],
    ["H3 | H2", "h3", "h3_probability"],
  ];
  return (
    <section className="shadow-second-opinion" aria-label="Shadow ikinci görüş">
      <div className="shadow-second-head">
        <div>
          <span className="eyebrow">SHADOW · İKİNCİ GÖRÜŞ</span>
          <h3>{prediction ? "Model görüşü" : "Model öğreniyor"}</h3>
        </div>
        <span className="tag blue">
          {String(data?.model_maturity || "INSUFFICIENT")}
        </span>
      </div>
      {error ? (
        <p className="shadow-empty">Shadow verisine şu anda ulaşılamıyor.</p>
      ) : !data ? (
        <div className="shadow-mini-skeleton" aria-label="Shadow yükleniyor" />
      ) : prediction ? (
        <div className="shadow-values">
          {values.map(([label, head, key]) => (
            <div key={head}>
              <small>{label}</small>
              <strong>{display(head, key)}</strong>
            </div>
          ))}
        </div>
      ) : (
        <p className="shadow-empty">Henüz yeterli veri yok · model öğreniyor.</p>
      )}
      <footer>Shadow yalnız ikinci görüş sağlar · Radar kararını değiştirmez.</footer>
    </section>
  );
}
function Signals() {
  const [bucket, setBucket] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const query = () => {
    const p = new URLSearchParams();
    if (page > 1) p.set("page", String(page));
    if (bucket) p.set("score_bucket", bucket);
    if (status) p.set("status", status);
    const value = p.toString();
    return value ? `?${value}` : "";
  };
  const result = useLoad(() => api.signals(query()), [bucket, status, page], { cacheKey: `history:${query()}` });
  const daily = useLoad(api.daily, [], { cacheKey: "history-daily" });
  const days = Array.isArray(daily.data) ? daily.data : [];
  const latest = days[0] || {};
  return (
    <>
      <Header
        title="Sinyal Takibi"
        subtitle="Alım aktivasyonundan stop ve hedeflere kadar kronolojik, denetlenebilir sonuçlar"
      />
      {daily.error && <State error={daily.error} />}
      <p className="muted">Son kayıtlı sinyal günü: {String(latest.date ?? "Veri yok")}</p>
      <section className="tracking-summary">
        <Metric label="Toplam sinyal" value={latest.total == null ? "—" : Number(latest.total)} />
        <Metric label="Alım gerçekleşti" value={latest.entered == null ? "—" : Number(latest.entered)} />
        <Metric label="Alım olmadı" value={latest.no_entry == null ? "—" : Number(latest.no_entry)} />
        <Metric label="Stop" value={latest.stopped == null ? "—" : Number(latest.stopped)} />
        <Metric
          label="H1 / H2 / H3"
          value={`${String(latest.h1_hits ?? "—")} / ${String(latest.h2_hits ?? "—")} / ${String(latest.h3_hits ?? "—")}`}
        />
      </section>
      <div className="method-note">
        <b>Ölçüm kuralı</b>
        <span>
          İlk 8 mumda alım bandı aranır. Girişten sonra 16 mum izlenir. Aynı
          mumdaki stop/hedef belirsizliğinde stop önce kabul edilir.
        </span>
      </div>
      <div className="tabs" aria-label="İşlem sonucu filtresi">
        {[
          ["", "Tümü"],
          ["WAITING_ENTRY", "Alım bekliyor"],
          ["ENTRY_ACTIVE", "Aktif"],
          ["NO_ENTRY", "Alım olmadı"],
          ["STOPPED", "Stop"],
          ["H3_REACHED", "H3"],
          ["EXPIRED_H0", "Hedef yok"],
          ["EXPIRED_H1", "Süre doldu H1"],
          ["EXPIRED_H2", "Süre doldu H2"],
        ].map(([key, label]) => (
          <button
            key={key || "all-status"}
            className={status === key ? "active" : ""}
            onClick={() => { setStatus(key); setPage(1); }}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="tabs" aria-label="Radar skoru filtresi">
        {["", "90+", "80-89", "70-79"].map((x) => (
          <button
            key={x || "all-score"}
            className={bucket === x ? "active" : ""}
            onClick={() => { setBucket(x); setPage(1); }}
          >
            {x || "Tüm skorlar"}
          </button>
        ))}
      </div>
      <section className="panel">
        {!result.data ? (
          <State error={result.error} />
        ) : result.data.length ? (
          <div className="history-list">
            {result.data.map((s) => (
              <SignalHistory key={s.signal_id || `${s.symbol}-${s.timestamp}`} signal={s} />
            ))}
          </div>
        ) : (
          <State empty text="Bu filtrelerle eşleşen işlem planı yok." />
        )}
        <div className="tabs">
          <button disabled={page === 1 || result.loading} onClick={() => setPage((x) => x - 1)}>Önceki</button>
          <span>Sayfa {page}</span>
          <button disabled={result.loading || (result.data?.length ?? 0) < 50} onClick={() => setPage((x) => x + 1)}>Sonraki</button>
        </div>
      </section>
    </>
  );
}
function SignalHistory({ signal: s }: { signal: Signal }) {
  const outcome = (h: string) => s.outcomes?.[h];
  const pct = (v: unknown) =>
    typeof v === "number" ? `%${trNumber(v * 100)}` : "—";
  const audit = s.audit || {};
  const prediction = s.shadow_prediction || {};
  const quality = (prediction.head_quality || {}) as Record<
    string,
    Record<string, unknown>
  >;
  const shadowValue = (head: string, value: unknown) => {
    if (typeof value !== "number") return "—";
    return quality[head]?.display === "PROBABILITY"
      ? `%${trNumber(value * 100, 1)}`
      : `Skor ${trNumber(value * 100, 0)}/100`;
  };
  const plan = s.trade_plan_snapshot;
  const state = String(
    audit.result_classification || s.lifecycle || "OUTCOME_PENDING",
  );
  const level = (hit: unknown, terminal = false) =>
    hit
      ? `Gerçekleşti · ${trDate(String(hit))}`
      : terminal
        ? "Ulaşılmadı"
        : "Takip sürüyor";
  const terminal = Boolean(audit.terminal_at);
  return (
    <article className="history-card professional">
      <div className="trade-head">
        <div>
          <Link to={`/symbol/${s.symbol}`}>
            <strong>{s.symbol}</strong>
          </Link>
          <span
            className={`tag ${state === "STOPPED" ? "danger" : state.includes("H3") ? "positive" : "blue"}`}
          >
            {trLabel(state)}
          </span>
        </div>
        <span className="score">{s.radar_score}</span>
      </div>
      <p>
        {trDate(s.signal_timestamp || s.timestamp)} · Referans{" "}
        {trNumber(s.reference_price ?? s.price)} ·{" "}
        {trLabel(s.radar_class || s.classification)}
      </p>
      {plan ? (
        <>
          <div className="execution-path">
            <div
              className={
                audit.entry_hit_at ? "done" : terminal ? "missed" : "active"
              }
            >
              <small>1 · ALIM</small>
              <b>
                {trNumber(plan.entry_zone_low!)}–
                {trNumber(plan.entry_zone_high!)}
              </b>
              <span>
                {audit.entry_hit_at
                  ? `Gerçekleşti · ${trDate(String(audit.entry_hit_at))}`
                  : state === "NO_ENTRY"
                    ? "Pencere kapandı · gerçekleşmedi"
                    : terminal ? "Giriş gerçekleşmedi" : state === "WAITING_ENTRY" ? "8 mumluk giriş penceresi" : "Giriş durumu henüz doğrulanmadı"}
              </span>
            </div>
            <div className={audit.stop_hit_at ? "stopped" : "muted-step"}>
              <small>2 · STOP</small>
              <b>{trNumber(plan.stop_price!)}</b>
              <span>
                {audit.entry_hit_at
                  ? level(audit.stop_hit_at, terminal)
                  : "Alım sonrası izlenir"}
              </span>
            </div>
            {(plan.targets || []).map((t, i) => (
              <div
                className={
                  audit[`target${i + 1}_hit_at`] ? "done" : "muted-step"
                }
                key={t.price}
              >
                <small>
                  {i + 3} · H{i + 1}
                </small>
                <b>{trNumber(t.price)}</b>
                <span>
                  {audit.entry_hit_at
                    ? level(audit[`target${i + 1}_hit_at`], terminal)
                    : "Alım sonrası izlenir"}
                </span>
              </div>
            ))}
          </div>
          {s.shadow_prediction && (
            <section className="research-card" aria-label="Araştırma shadow">
              <div className="research-head">
                <div>
                  <small>ARAŞTIRMA / SHADOW</small>
                  <b>Bu bölüm Radar kararını etkilemez.</b>
                </div>
                <span className="tag neutral">
                  {String(prediction.confidence || "SHADOW")}
                </span>
              </div>
              <div className="research-grid">
                <Metric label="Radar Gücü" value={`${s.radar_score}/100`} />
                <Metric label="ML Shadow" value={shadowValue("entry", prediction.entry_probability)} />
                <Metric label="Expected R" value={typeof prediction.expected_r === "number" ? trNumber(prediction.expected_r, 2) : "Yetersiz veri"} />
                <Metric label="R aralığı q10–q90" value={typeof prediction.q10_r === "number" && typeof prediction.q90_r === "number" ? `${trNumber(prediction.q10_r, 2)} – ${trNumber(prediction.q90_r, 2)}` : "Yetersiz veri"} />
                <Metric label="Model kalite" value={String(prediction.model_quality || prediction.confidence || "Araştırılıyor")} />
                <Metric label="Sample maturity" value={String(prediction.sample_maturity || "INSUFFICIENT_DATA")} />
              </div>
              <div className="prediction-strip">
                <b>Calibration kapılı koşullu görevler</b>
                <span>Alım {shadowValue("entry", prediction.entry_probability)}</span>
                <span>Stop-before-H1 {shadowValue("stop", prediction.stop_probability)}</span>
                <span>H1 {shadowValue("h1", prediction.h1_probability)}</span>
                <span>H2|H1 {shadowValue("h2", prediction.h2_probability)}</span>
                <span>H3|H2 {shadowValue("h3", prediction.h3_probability)}</span>
              </div>
            </section>
          )}
        </>
      ) : (
        <p>
          Bu eski sinyalde sabit işlem planı bulunmadığı için giriş/stop/hedef
          sonucu üretilmedi.
        </p>
      )}
      <details className="market-outcomes">
        <summary>Piyasa hareketi ayrıntıları</summary>
        <div className="outcome-grid">
          {[
            ["+15 dk", "15m"],
            ["+30 dk", "30m"],
            ["+60 dk", "60m"],
            ["+120 dk", "120m"],
            ["Gün sonu", "EOD"],
            ["Ertesi gün", "NEXT_DAY"],
          ].map(([l, h]) => (
            <Metric key={h} label={l} value={pct(outcome(h)?.forward_return)} />
          ))}
        </div>
      </details>
    </article>
  );
}
function Tracking() {
  const tracking = useLoad(api.tracking, [], { cacheKey: "tracking-groups-v2", refreshMs: 60_000 });
  const names: Record<string, string> = {
    waiting: "Giriş bekleyen sinyal planları",
    active: "Aktif sinyal planları",
    completed: "Bugün tamamlanan sinyal planları",
    unprocessed: "Bugün sonucu henüz işlenmemiş sinyaller",
  };
  return <>
    <Header title="Takip" subtitle="Sinyal planları ile otomatik sanal portföy ayrı izlenir" />
    <div className="read-status">
      <span>{tracking.error ? "Bağlantı sorunu — son alınan veri" : tracking.refreshing ? "Güncelleniyor" : "Otomatik yenileme: 60 sn"}</span>
      <button onClick={tracking.reload}>Yenile</button>
    </div>
    <Portfolio embedded />
    <SectionHeader title="Sinyal planları" subtitle="Araştırma amaçlı plan takibi; sanal portföyde gerçekleşmiş alım anlamına gelmez." />
    {!tracking.data ? <State error={tracking.error} /> : <div className="tracking-groups">
      {(tracking.data.groups || []).map((group) => <section className="panel tracking-group" key={group.key}>
        <div className="section-title"><h2>{names[group.key] || group.key}</h2><span>{group.count}</span></div>
        {group.rows.length ? group.rows.map((row) => <SignalHistory key={row.signal_id} signal={row} />) :
          <State empty text="Bu grupta kayıt yok." />}
        {group.count > group.rows.length && <p className="muted">Son {group.rows.length} kayıt gösteriliyor. <Link to="/history">Sinyal geçmişini aç</Link></p>}
      </section>)}
    </div>}
  </>;
}
function Portfolio({ embedded = false }: { embedded?: boolean }) {
  const result = useLoad(api.performance, [], { cacheKey: "tracking-performance-v2", refreshMs: 60_000 });
  const trades = useLoad(api.trades, [], { cacheKey: "tracking-trades-v2", refreshMs: 60_000 });
  const pending = useLoad(api.pending, [], { cacheKey: "tracking-paper-pending", refreshMs: 60_000 });
  const d = result.data;
  const rows = trades.data || [];
  return (
    <>
      {!embedded && <Header title="Paper Portföy" subtitle="Açık ve kapanmış sanal işlemler" />}
      {embedded && <SectionHeader title="Paper Portföy" subtitle="Açık ve kapanmış sanal işlemler" />}
      <div className="warning">
        <b>PAPER ONLY</b> — Gerçek emir veya broker bağlantısı yoktur.
      </div>
      {!d ? (
        <State error={result.error} />
      ) : (
        <section className="metrics">
          {[
            ["Gerçekleşen K/Z", d.realized_pnl],
            ["Açık Pozisyon", d.open_positions],
            ["Kapalı İşlem", d.closed_trades],
            ["Giriş Bekleyen", pending.data?.length ?? "Veri yok"],
            ["Güncel Portföy", d.mtm_equity ?? "Veri yok"],
          ].map(([a, b]) => (
            <article key={String(a)}>
              <small>{String(a)}</small>
              <strong>{typeof b === "number" ? trNumber(b) : String(b)}</strong>
            </article>
          ))}
        </section>
      )}
      <section className="panel">
        <div className="panelhead"><h2>Otomatik giriş bekleyenler</h2><button onClick={() => { pending.reload(); trades.reload(); result.reload(); }}>Yenile</button></div>
        <p>Uygun Radar sinyali sonrası tamamlanmış fiyat barı beklenir. Giriş kesinleşmeden pozisyon açılmaz.</p>
        {!pending.data ? <State error={pending.error} /> : pending.data.length ? pending.data.map((row) => (
          <article className="status" key={row.execution_id}>
            <Link to={`/symbol/${row.symbol}`}><b>{row.symbol}</b></Link>
            <span>{trDate(row.requested_at)} · {trLabel(row.status)}</span>
          </article>
        )) : <State empty text="Giriş bekleyen sanal işlem yok." />}
      </section>
      {(result.error || trades.error || pending.error) && <State error="Portföy verileri güncellenemedi." />}
      {!trades.data ? <State error={trades.error} /> : <>
      <TradeSection
        title="Açık Pozisyonlar"
        rows={rows.filter((x) => !x.exit_time && x.status !== "UNVERIFIABLE")}
      />
      <TradeSection
        title="Kapalı İşlemler"
        rows={rows.filter((x) => Boolean(x.exit_time))}
      />
      {rows.some((x) => x.status === "UNVERIFIABLE") && <TradeSection
        title="Doğrulanamayan İşlemler"
        rows={rows.filter((x) => x.status === "UNVERIFIABLE")}
      />}
      </>}
    </>
  );
}
function SectionHeader({ title, subtitle }: { title: string; subtitle: string }) {
  return <div className="section-header"><div><span className="eyebrow">TAKİP</span><h2>{title}</h2><p>{subtitle}</p></div></div>;
}
function TradeSection({ title, rows }: { title: string; rows: PaperTrade[] }) {
  const empty = title.startsWith("Açık")
    ? "Henüz gerçek Radar paper işlemi yok. Uygun sinyaller oluştuğunda sanal işlemler burada izlenecek."
    : title.startsWith("Doğrulanamayan")
      ? "Doğrulanamayan işlem yok."
      : "Henüz kapanmış gerçek Radar paper işlemi yok.";
  return (
    <section className="panel">
      <h2>{title}</h2>
      {rows.length ? (
        <div className="trade-list">
          {rows.map((t) => (
            <article key={t.trade_id}>
              <div className="trade-head">
                <b>{t.symbol}</b>
                <span className="tag neutral">
                  {t.status === "UNVERIFIABLE" ? "Doğrulanamıyor" : t.exit_time ? "Kapandı" : "Açık"}
                </span>
              </div>
              <dl>
                <dt>Giriş</dt>
                <dd>{trNumber(t.entry_price)}</dd>
                <dt>Adet</dt>
                <dd>{trNumber(t.position_size, 0)}</dd>
                <dt>Maliyet</dt>
                <dd>{trNumber(t.entry_price * t.position_size)} TL</dd>
                <dt>Stop</dt>
                <dd>{trNumber(t.stop_price)}</dd>
                <dt>Hedef 1</dt>
                <dd>{trNumber(t.target_1)}</dd>
                <dt>Hedef 2</dt>
                <dd>{trNumber(t.target_2)}</dd>
                {t.exit_time && (
                  <>
                    <dt>Çıkış</dt>
                    <dd>{trNumber(t.exit_price)}</dd>
                    <dt>Gerçekleşen K/Z</dt>
                    <dd>{trNumber(t.net_return)} TL</dd>
                    <dt>Çıkış nedeni</dt>
                    <dd>{trLabel(t.exit_reason)}</dd>
                  </>
                )}
              </dl>
              {t.status === "UNVERIFIABLE" && (
                <p>{t.exit_reason === "UNVERIFIABLE_INVALID_LEVELS"
                  ? "Geçersiz giriş / hedef seviyeleri."
                  : "Geçmiş fiyat verisi veya işlem kanıtı eksik."} Aktif portföyden ayrıldı; K/Z hesaplanmadı.</p>
              )}
              {!t.exit_time && t.status !== "UNVERIFIABLE" && (
                <p>
                  Güncel araştırma fiyatı yoksa gerçekleşmemiş K/Z uydurulmaz.
                </p>
              )}
            </article>
          ))}
        </div>
      ) : (
        <State empty text={empty} />
      )}
    </section>
  );
}
function Analysis() {
  const ml = useLoad(api.ml, [], { cacheKey: "analysis-ml" });
  const acc = useLoad(api.accuracy, [], { cacheKey: "analysis-accuracy" });
  const evidence = useLoad(api.evidence, [], { cacheKey: "analysis-evidence" });
  const dailyScan = useLoad(api.dailyScan, [], { cacheKey: "analysis-daily-scan" });
  const ready = ml.data?.status === "MODEL_READY" && Boolean(ml.data?.current_model);
  return (
    <>
      <Header
        title="Öğrenme ve Doğrulama"
        subtitle="Giriş, stop ve hedef olasılıklarını yalnız sonuçlanmış gerçek planlardan öğrenir"
      />
      <div className="read-status"><span>Araştırma verileri</span><button onClick={() => { ml.reload(); acc.reload(); evidence.reload(); dailyScan.reload(); }}>Yenile</button></div>
      {(ml.error || acc.error || evidence.error) && <State error="Bazı analiz verileri alınamadı." />}
      <section className="analysis-summary">
        <Metric
          label="Toplam Radar sinyali"
          value={ml.data?.observations == null ? "—" : Number(ml.data.observations)}
        />
        <Metric
          label="Temiz eğitim örneği"
          value={ml.data?.training_eligible == null ? "—" : Number(ml.data.training_eligible)}
        />
        <Metric
          label="Üretilen tahmin"
          value={ml.data?.predictions == null ? "—" : Number(ml.data.predictions)}
        />
      </section>
      <section className="panel shadow evidence-dashboard">
        <div className="panelhead">
          <div>
            <span className="eyebrow">KANIT DURUMU</span>
            <h2>Araştırma ve doğrulama</h2>
            <p>Geçmiş sonuçlar ve eğitim dışı test verileri biriktikçe güncellenir.</p>
          </div>
          <span className="tag neutral">Radar kararına etkisi: YOK</span>
        </div>
        {!evidence.data ? <State error={evidence.error} /> : (
          <div className="learning-grid">
            <dt>Rapor zamanı</dt><dd>{trDate(evidence.data.generated_at as string)}</dd>
            <dt>Rapor durumu</dt><dd>{evidence.data.snapshot_status === "CURRENT" ? "Güncel rapor" : "Eski / doğrulanmamış rapor"}</dd>
            <dt>15 dk kayıt</dt><dd>{String(evidence.data["15m_observations"] || 0)}</dd>
            <dt>5 dk kayıt</dt><dd>{String(evidence.data["5m_observations"] || 0)}</dd>
            <dt>5 dk veri kalitesi</dt><dd>{String((evidence.data.latency as Record<string, unknown>)?.maturity || "INSUFFICIENT")}</dd>
            <dt>Sonuçlanmış örnek</dt><dd>{String(evidence.data.mature_labels || 0)}</dd>
            <dt>Eğitim dışı örnek / dönem</dt><dd>{String(evidence.data.oos_sample || 0)} / {String(evidence.data.walk_forward_folds || 0)}</dd>
            <dt>Tahmin üstünlüğü</dt><dd>{trLabel(String(evidence.data.predictive_edge || "INSUFFICIENT"))}</dd>
            <dt>Ekonomik üstünlük</dt><dd>{trLabel(String(evidence.data.economic_edge || "INSUFFICIENT"))}</dd>
            <dt>Mevcut strateji</dt><dd>{String(evidence.data.current_champion)}</dd>
            <dt>Alternatif model</dt><dd>{String(evidence.data.best_challenger || "Henüz yok")}</dd>
            <dt>Model karşılaştırması</dt><dd>{String(evidence.data.challenger_vs_champion)}</dd>
            <dt>Beklenen R iyileşmesi</dt><dd>{evidence.data.expected_r_improvement == null ? "INSUFFICIENT" : String(evidence.data.expected_r_improvement)}</dd>
            <dt>Düşüş farkı</dt><dd>{evidence.data.drawdown_difference == null ? "INSUFFICIENT" : String(evidence.data.drawdown_difference)}</dd>
            <dt>Model durumu</dt><dd>{String(evidence.data.model_status)}</dd>
            <dt>Otomatik model değişimi</dt><dd>Hayır</dd>
          </div>
        )}
      </section>
      <section className="panel shadow">
        <div className="panelhead">
          <div>
            <h2>
              Shadow model{" "}
              <Info
                label="Shadow"
                text="Tahminler ölçülür ancak Radar puanını veya paper işlemi otomatik değiştirmez."
              />
            </h2>
            <p>
              16 teknik özellik · 5 olasılık başlığı · kronolojik 60/20/20 ayrım
              · 16 örnek embargo.
            </p>
          </div>
          <span
            className={`tag ${ml.data?.model_type === "ENTRY_AWARE_LOGISTIC" ? "positive" : "amber"}`}
          >
            {trLabel(
              String(ml.data?.model_type || ml.data?.status || "Bilinmiyor"),
            )}
          </span>
        </div>
        {!ml.data ? (
          <State error={ml.error} />
        ) : !ready ? (
          <div className="state compact-state">
            Giriş duyarlı sonuçlar birikiyor; eğitim eşiği henüz oluşmadı.
          </div>
        ) : (
          <dl className="learning-grid">
            <dt>Model</dt>
            <dd>{String(ml.data.current_model ?? "Henüz yok")}</dd>
            <dt>Örnek olgunluğu</dt>
            <dd>{trLabel(String(ml.data.sample_maturity ?? "Bilinmiyor"))}</dd>
            <dt>Eğitime uygun / eşik</dt>
            <dd>
              {String(ml.data.training_eligible)} /{" "}
              {String(ml.data.training_threshold)}
            </dd>
            <dt>Son başarılı eğitim</dt>
            <dd>{trDate(ml.data.last_successful_training as string)}</dd>
          </dl>
        )}
        <div className="method-note">
          <b>Güvenlik sınırı</b>
          <span>
            Model olasılık üretir; yeterli out-of-sample kanıt ve açık promotion
            kararı olmadan Radar seçimlerini değiştirmez.
          </span>
        </div>
      </section>
      <section className="panel">
        <h2>Günlük analiz</h2>
        {!dailyScan.data ? <State error={dailyScan.error} /> : <>
          <p>{dailyScan.data.stale === false ? "Son tamamlanmış seans" : "Güncel günlük rapor henüz doğrulanmadı."}</p>
          <dl className="learning-grid">
            <dt>Seans tarihi</dt><dd>{String(dailyScan.data.session_date ?? "Doğrulanmamış")}</dd>
            <dt>Rapor zamanı</dt><dd>{trDate(dailyScan.data.generated_at as string)}</dd>
            <dt>Tarama kapsamı</dt><dd>{dailyScan.data.coverage_percent == null ? "—" : `%${trNumber(Number(dailyScan.data.coverage_percent))}`}</dd>
          </dl>
          {dailyScan.data.stale === false && Array.isArray(dailyScan.data.candidates) &&
            (dailyScan.data.candidates.length ? <div className="trade-list">{(dailyScan.data.candidates as Record<string, unknown>[]).map((row) => <article className="status" key={String(row.symbol)}><Link to={`/symbol/${String(row.symbol)}`}>{String(row.symbol)}</Link><b>{String(row.score ?? "—")} / 100</b></article>)}</div> : <State empty text="Bu seansta aday yok." />)}
        </>}
      </section>
      <section className="panel">
        <h2>Skor Grupları · gözlenen plan sonuçları</h2>
        {!acc.data ? (
          <State error={acc.error} />
        ) : acc.data.length ? (
          <div className="bucket-grid">
            {acc.data.map((x, i) => (
              <article key={String(x.bucket ?? i)}>
                <h3>{String(x.bucket ?? "Grup")}</h3>
                <dl>
                  <dt>Sinyal</dt>
                  <dd>{String(x.unique_signals ?? 0)}</dd>
                  <dt>120 dk olgun</dt>
                  <dd>{String(x.mature_signals ?? 0)}</dd>
                  <dt>H1</dt>
                  <dd>
                    {x.h1_hit_rate == null
                      ? "—"
                      : `%${trNumber(Number(x.h1_hit_rate) * 100)}`}
                  </dd>
                  <dt>H2</dt>
                  <dd>
                    {x.h2_hit_rate == null
                      ? "—"
                      : `%${trNumber(Number(x.h2_hit_rate) * 100)}`}
                  </dd>
                  <dt>H3</dt>
                  <dd>
                    {x.h3_hit_rate == null
                      ? "—"
                      : `%${trNumber(Number(x.h3_hit_rate) * 100)}`}
                  </dd>
                  <dt>Stop önce</dt>
                  <dd>
                    {x.stop_first_rate == null
                      ? "—"
                      : `%${trNumber(Number(x.stop_first_rate) * 100)}`}
                  </dd>
                </dl>
              </article>
            ))}
          </div>
        ) : (
          <State empty text="Henüz sonuçlanan plan yok." />
        )}
      </section>
    </>
  );
}
function System() {
  const sys = useLoad(api.system, [], { cacheKey: "system-overview", refreshMs: 60_000 });
  const sum = useLoad(api.summary, [], { cacheKey: "dashboard-summary", refreshMs: 60_000 });
  const universe = useLoad(api.universe, [], { cacheKey: "universe-summary" });
  const jobs = Array.isArray(sys.data?.worker_jobs)
    ? (sys.data.worker_jobs as Record<string, unknown>[])
    : [];
  const scan = jobs.find((x) => String(x.job_name).includes("scan"));
  const subsystems = (sys.data?.subsystems || {}) as Record<
    string,
    { status?: string; metrics?: Record<string, unknown> }
  >;
  const provider = subsystems.provider?.metrics;
  const marketData = subsystems.market_data_freshness?.metrics;
  const missing = typeof provider?.missing_symbols === "number" ? provider.missing_symbols : null;
  const stale = typeof marketData?.stale_symbols === "number" ? marketData.stale_symbols : null;
  const latency = typeof provider?.latency_p50_seconds === "number" ? provider.latency_p50_seconds : null;
  const newData = sum.error || sys.error ? "UNKNOWN" : sum.data?.freshness.state ?? "UNKNOWN";
  const newDataText = {
    MARKET_CLOSED: "Piyasa kapalı — son tamamlanmış veriler gösteriliyor.",
    STALE: "Radar verisi eski; güncel koşul doğrulanamaz.",
    DELAYED: "Radar verisi gecikmeli; güncel koşul doğrulanamaz.",
    FRESH: "Veri alınıyor; anlık fiyat değildir.",
    UNKNOWN: "Veri durumu bilinmiyor.",
  }[newData];
  const providerStatus = subsystems.provider?.status;
  const providerText = providerStatus === "DEGRADED" && missing !== null && missing > 0
    ? "Kısmi veri erişimi" : providerStatus;
  const overall = String(sys.data?.overall_status ?? "UNKNOWN");
  const overallText = overall === "DEGRADED" && providerStatus === "DEGRADED"
    ? "Kısıtlı çalışıyor" : trLabel(overall);
  const freshnessStatus = subsystems.market_data_freshness?.status;
  const freshnessText = freshnessStatus === "HEALTHY" && stale !== null && stale > 0
    ? "Bazı hisseler gecikmeli" : freshnessStatus === "HEALTHY"
      ? "İzin verilen aralıkta" : freshnessStatus;
  return (
    <>
      <Header title="Sistem" subtitle="BIST Radar çalışma durumu" />
      <div className="read-status"><span>Genel durum: {sys.error ? "Bilinmiyor" : overallText}</span><button onClick={() => { sys.reload(); sum.reload(); universe.reload(); }}>Yenile</button></div>
      {(sys.error || sum.error || universe.error) && <State error="Sistem durumu tamamen doğrulanamadı." />}
      <section className="panel system-board">
        <Status
          label="API"
          value={String(subsystems.api?.status || (sys.error ? "DEGRADED" : "UNKNOWN"))}
        />
        <Status
          label="Veritabanı"
          value={String(sys.data?.database || "UNKNOWN")}
        />
        <Status
          label="Veri Kaynağı"
          value={String(providerText || sum.data?.provider_health || "UNKNOWN")}
        />
        <Status
          label="Piyasa"
          value={!sum.data || sum.error ? "UNKNOWN" : sum.data.market_open ? "OPEN" : "CLOSED"}
        />
        <Status
          label="Otomatik Tarama"
          value={String(subsystems.scan_scheduler?.status || scan?.status || "UNKNOWN")}
        />
        <Status
          label="Veri Tazeliği"
          value={String(freshnessText || "UNKNOWN")}
        />
        <Status
          label="Araştırma Döngüsü"
          value={String(subsystems.research_cycle?.status || "UNKNOWN")}
        />
        <Status
          label="ML Shadow"
          value={String(subsystems.ml_shadow?.status || "UNKNOWN")}
        />
        <div className="status status-wide">
          <span>Veri akışı</span>
          <b className="muted">{newDataText}</b>
        </div>
        {missing !== null && missing > 0 && <p className="method-note">Yahoo Finance: {String(provider?.available_symbols ?? "—")} / {String(universe.data?.total_active_equities ?? provider?.requested_symbols ?? "—")} hisseye erişiliyor. {missing} hissede veri yok. Bu durum sistemin tamamen durduğu anlamına gelmez.</p>}
        {stale !== null && stale > 0 && sum.data?.market_open && <p className="method-note">{stale} hissede veri yaşı kabul edilen sınırı aşıyor.</p>}
        <div className="time-status">
          <span><small>Son alınan 15 dk mumun başlangıcı</small><b>{trDate(marketData?.latest_completed_market_bar as string)}</b></span>
          <span><small>Radar veri yaşı</small><b>{sum.data?.freshness.age_minutes == null ? "—" : `${trNumber(sum.data.freshness.age_minutes, 1)} dk`}</b></span>
          <span><small>Veri erişim kapsamı</small><b>{provider?.coverage_percent == null ? "—" : `%${trNumber(Number(provider.coverage_percent))}`}</b></span>
          <span><small>Veri kaynağı ortanca gecikme</small><b>{latency === null ? "—" : `${trNumber(latency / 60, 1)} dk`}</b></span>
          <span><small>Gecikme (ölçümlerin %95’i bu sürenin altında)</small><b>{subsystems.provider?.metrics?.latency_p95_seconds == null ? "—" : `${trNumber(Number(subsystems.provider.metrics.latency_p95_seconds) / 60, 1)} dk`}</b></span>
          <span>
            <small>Son veri güncelleme</small>
            <b>{trDate(sum.data?.last_data_update)}</b>
          </span>
          <span>
            <small>Son veri alma denemesi</small>
            <b>{trDate(sum.data?.last_provider_attempt)}</b>
          </span>
          <span>
            <small>Son Radar taraması</small>
            <b>{trDate(sum.data?.last_scan)}</b>
          </span>
          <span>
            <small>Radar taramasında kullanılan mumun başlangıcı</small>
            <b>{trDate(sum.data?.data_timestamp)}</b>
          </span>
        </div>
      </section>
      <UniverseSummary data={universe.data} />
      <section className="panel">
        <h2>Operasyon Güvenliği</h2>
        <p>
          Yalnız araştırma ve paper trading. Canlı işlem kapalıdır; Shadow karar
          vermez.
        </p>
      </section>
    </>
  );
}
function UniverseSummary({ data }: { data?: Record<string, unknown> }) {
  const cells = [
    ["Aktif paylar", data?.total_active_equities],
    ["Verisi alınabilen", data?.provider_available],
    ["Güncel", data?.fresh],
    ["Radar’a uygun", data?.eligible_for_radar],
    ["Son taranan", data?.actually_scanned],
    [
      "Kapsama",
      data?.scan_coverage_percent == null
        ? "Veri yok"
        : `%${trNumber(Number(data.scan_coverage_percent))}`,
    ],
  ];
  return (
    <section className="panel">
      <h2>BIST Tüm Evreni</h2>
      <div className="metrics">
        {cells.map(([label, value]) => (
          <article key={String(label)}>
            <small>{String(label)}</small>
            <strong>{value == null ? "Veri yok" : String(value)}</strong>
          </article>
        ))}
      </div>
      {Number(data?.provider_unavailable || 0) > 0 && (
        <p>
          {String(data?.provider_unavailable)} sembolde Yahoo verisi alınamadı.
        </p>
      )}
      {Number(data?.limited_history || 0) > 0 && (
        <p>
          {String(data?.limited_history)} sembolde full Radar için henüz yeterli
          15 dakikalık geçmiş yok.
        </p>
      )}
    </section>
  );
}
function Status({ label, value }: { label: string; value: string }) {
  return (
    <div className="status">
      <span>{label}</span>
      <b className={["HEALTHY", "OPEN"].includes(value) ? "ok" : "muted"}>
        {trLabel(value)}
      </b>
    </div>
  );
}
export default function App() {
  return <Shell />;
}
