"use client";

/**
 * The journey, assembled.
 *
 * One route, six phases, three environments. The cosmic canvas mounts for
 * DISCOVER and EXPLORE and unmounts entirely for READ — the separation
 * the brief asks for is enforced here, not by hiding things with CSS.
 *
 * It unmounts through an exit animation rather than on the spot, because the
 * change between those worlds is the one moment in the product worth spending
 * motion on. See COSMOS/VEIL below and the page-setting sequence in Reader.
 */

import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { AnimatePresence, MotionConfig, motion, useReducedMotion } from "framer-motion";
import { useCallback, useEffect, useRef, useState } from "react";

import { Clarify } from "@/components/Clarify";
import { Cursor } from "@/components/Cursor";
import { Growth } from "@/components/Growth";
import { Hero } from "@/components/Hero";
import { Journey } from "@/components/tree/Journey";
import { KnowledgeTree } from "@/components/tree/KnowledgeTree";
import { Reader } from "@/components/reader/Reader";
import { Selector } from "@/components/selector/Selector";
import { useAuth } from "@/components/auth/AuthProvider";
import { WelcomeExperience } from "@/components/welcome/WelcomeExperience";
import {
  ExplanationPanel,
  type ExplanationPanelState,
} from "@/components/selector/ExplanationPanel";
import type { SelectionActionPayload } from "@/components/selector/actions";
import { TermPanel, type TermPanelState } from "@/components/terms/TermPanel";
import { TermTreeMode } from "@/components/terms/TermTreeMode";
import { TreeModeToggle } from "@/components/terms/TreeModeToggle";
import { LearningMemoryPanel } from "@/components/LearningMemoryPanel";
import {
  explainSelection,
  explainTerm,
  fetchTermTree,
  fetchTerms,
  type TermMarker,
  type TermTreeNode,
  type TrailStep,
} from "@/lib/api";
import { hydratePreferences, useJourney } from "@/lib/store";

/* WebGL never runs on the server, and the bundle shouldn't reach a reader
   who only ever opens a lesson. */
const CosmosCanvas = dynamic(
  () => import("@/components/cosmos/CosmosCanvas").then((m) => m.CosmosCanvas),
  { ssr: false },
);

/**
 * The world-change.
 *
 * DISCOVER and EXPLORE happen in a lit void; READ happens on paper. That change
 * is the one moment in the product worth spending motion on, so it is the only
 * place with a real orchestration: the void falls back and out over 900ms while
 * the page rises into the light on the other side of it. Everything else in the
 * app was quietened down to leave room for this.
 *
 * The scale is what makes it read as receding rather than dimming — the
 * starfield passes the viewer on its way out. Under reduced motion MotionConfig
 * drops the scale and the whole thing degrades to the crossfade it used to be.
 */
const COSMOS = {
  here: { opacity: 1, scale: 1, transition: { duration: 0.7, ease: [0.16, 1, 0.3, 1] } },
  gone: { opacity: 0, scale: 1.06, transition: { duration: 0.9, ease: [0.16, 1, 0.3, 1] } },
};

/* The veil is the dark ring holding the frame in. It opens outward past the
   edge instead of fading in place, so the void appears to let go. */
const VEIL = {
  here: { opacity: 1, scale: 1, transition: { duration: 0.7, ease: [0.16, 1, 0.3, 1] } },
  gone: { opacity: 0, scale: 1.34, transition: { duration: 1.05, ease: [0.16, 1, 0.3, 1] } },
};

function useNarrow(breakpoint = 760) {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia(`(max-width: ${breakpoint}px)`);
    const sync = () => setNarrow(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, [breakpoint]);
  return narrow;
}

export default function Page() {
  const s = useJourney();
  const router = useRouter();

  /**
   * The gate.
   *
   * `isLoading` is true until the provider's /me resolves against the server,
   * so nothing renders until the session has actually been checked. Rendering
   * the reader first and redirecting after would flash the whole application
   * at a visitor.
   *
   * This is a client-side convenience, not the security boundary. It decides
   * what to draw; the backend decides what is allowed, independently, via
   * api/guards.require_user. A client guard can always be bypassed by the
   * client — that is why it is not the only one.
   */
  const { isAuthenticated, isLoading, user, signOut } = useAuth();
  const [showWelcome, setShowWelcome] = useState(false);
  useEffect(() => {
    if (!isLoading && !isAuthenticated) router.replace("/login");
  }, [isLoading, isAuthenticated, router]);

  /* Show the welcome experience exactly once per sign-in. The login form
     sets a sessionStorage flag; this clears it and opens the portal. A
     page refresh, a new tab, or a returning session skips straight in. */
  useEffect(() => {
    if (!isLoading && isAuthenticated) {
      const fresh = sessionStorage.getItem("tt-fresh-login");
      if (fresh) {
        sessionStorage.removeItem("tt-fresh-login");
        setShowWelcome(true);
      }
    }
  }, [isLoading, isAuthenticated]);

  /* ------------------------------------------------- terminology */

  const [terms, setTerms] = useState<TermMarker[]>([]);
  const [panel, setPanel] = useState<TermPanelState | null>(null);
  const [treeOpen, setTreeOpen] = useState(false);
  const [treeNodes, setTreeNodes] = useState<TermTreeNode[]>([]);
  /**
   * Every explanation resolved this session, keyed the way trail steps are.
   *
   * Bubble mode letters each earlier balloon with the opening line of its
   * answer; without this it would have to re-ask the server for text the
   * reader has already read, one round trip per balloon on every render.
   */
  const [seen, setSeen] = useState<Record<string, string>>({});

  /* ------------------------------------------------- selector */

  /**
   * Selector mode is deliberately NOT persisted.
   *
   * readerMode and fontScale are preferences — how you like to read. This is a
   * mode you are in for a minute, and restoring it a week later would put the
   * reader in a state they did not ask for and cannot see the reason for.
   */
  const [selectorOn, setSelectorOn] = useState(false);
  const articleRef = useRef<HTMLElement | null>(null);
  const [explain, setExplain] = useState<ExplanationPanelState | null>(null);
  /** The payload the panel is showing, so Try again can re-send exactly it. */
  const lastExplained = useRef<SelectionActionPayload | null>(null);
  /** Cancels an in-flight explanation when a newer one is asked for. */
  const explainAbort = useRef<AbortController | null>(null);

  /**
   * Explain a selection.
   *
   * Opens the panel first, in its waiting state, then fills it. Doing it the
   * other way — waiting for the answer and then opening — leaves the reader
   * with a pressed button and nothing happening for a second or two, which
   * reads as a broken click.
   */
  const askForExplanation = useCallback(async (payload: SelectionActionPayload) => {
    lastExplained.current = payload;
    explainAbort.current?.abort();
    const controller = new AbortController();
    explainAbort.current = controller;

    // The terminology panel and this one share the side panel's position, so
    // only one may be open. Explaining a passage supersedes a term.
    setPanel(null);
    setExplain({
      selectedText: payload.selectedText,
      loading: true,
      error: null,
      data: null,
    });

    try {
      const res = await explainSelection(
        payload.selectedText,
        payload.context,
        payload.documentId,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setExplain({
        selectedText: payload.selectedText,
        loading: false,
        // A structured failure still arrives as 200 with success=false, so the
        // panel shows a retry rather than the page showing a network error.
        error: res.success ? null : res.error ?? "Unable to generate explanation",
        data: res.success ? res.explanation : null,
      });
    } catch (e) {
      if (controller.signal.aborted) return;
      setExplain({
        selectedText: payload.selectedText,
        loading: false,
        error: e instanceof Error ? e.message : "Unable to generate explanation",
        data: null,
      });
    }
  }, []);

  /**
   * Refresh the map after every panel change, and when it opens.
   *
   * Cheap — one indexed recursive query, no LLM — and it means the map is
   * never stale by the time the reader looks at it. Refreshing only on open
   * would show them the tree as it was before their last two clicks.
   */
  useEffect(() => {
    if (!s.sessionId || s.phase !== "reading") return;
    let cancelled = false;
    fetchTermTree(s.sessionId).then((t) => {
      if (!cancelled) setTreeNodes(t.nodes);
    });
    return () => {
      cancelled = true;
    };
  }, [s.sessionId, s.phase, panel?.termId, panel?.loading]);

  // Leaving the reading view closes the map with it — it describes one
  // article, and would be about the wrong thing on the next.
  useEffect(() => {
    if (s.phase !== "reading") setTreeOpen(false);
  }, [s.phase]);

  // Fetched AFTER the lesson renders, never before. The reading content must
  // not wait on terminology, and a failure here resolves to an empty list.
  useEffect(() => {
    if (s.phase !== "reading" || !s.sessionId) {
      setTerms([]);
      return;
    }
    let cancelled = false;
    fetchTerms(s.sessionId).then((t) => {
      if (!cancelled) setTerms(t);
    });
    return () => {
      cancelled = true;
    };
  }, [s.phase, s.sessionId, s.lesson?.nodeId]);

  // Closing the panel when the reader navigates keeps an explanation from
  // outliving the passage it was about.
  useEffect(() => {
    setPanel(null);
  }, [s.lesson?.nodeId]);

  // The Selector belongs to the page being read, so it does not follow the
  // reader out to the tree and back onto something else.
  useEffect(() => {
    if (s.phase !== "reading") {
      setSelectorOn(false);
      setExplain(null);
      explainAbort.current?.abort();
    }
  }, [s.phase]);

  // An explanation is about a passage on one page; it does not outlive it.
  useEffect(() => {
    setExplain(null);
    explainAbort.current?.abort();
  }, [s.lesson?.nodeId]);

  /**
   * Open a term — at page level, or one level deeper inside a panel.
   *
   * `parentTermId` is what makes this recursive: it names the node that was
   * clicked, so the same word under two different parents stays two different
   * nodes. Null means the click came from the page itself.
   */
  const askAboutTerm = useCallback(
    async (
      term: string,
      termId: string | null = null,
      direction: "deeper" | "back" = "deeper",
      /**
       * Where the click came from, which is what decides the breadcrumb.
       *
       * "panel" extends the route the reader is on; "page" and "jump" start a
       * fresh one. The server's ancestry cannot answer this: a term that
       * already exists at page level resolves to that shallow node, so its
       * ancestry stays length 1 no matter how deep the reader clicked to
       * reach it — and the breadcrumb disappears precisely when it is needed.
       */
      origin: "page" | "panel" | "jump" | "crumb" = "page",
    ) => {
      if (!s.sessionId) return;
      // Both panels occupy the same place, so asking about a term puts the
      // explanation away rather than stacking on top of it.
      setExplain(null);

      const step = (id: string | null): TrailStep => ({
        term_id: id ?? "",
        term,
        depth: 0,
      });

      const nextPath = (prev: TermPanelState | null): TrailStep[] => {
        if (origin === "panel" && prev) return [...prev.path, step(termId)];
        if (origin === "crumb" && prev) {
          const at = prev.path.findIndex(
            (p) => p.term.toLowerCase() === term.toLowerCase(),
          );
          return at >= 0 ? prev.path.slice(0, at + 1) : [step(termId)];
        }
        return [step(termId)];
      };

      // The loading state keeps the trail already on screen, so the breadcrumb
      // does not blink out and back while the next level is fetched.
      setPanel((prev) => ({
        term,
        termId,
        explanation: "",
        loading: true,
        error: null,
        trail: prev?.trail ?? [],
        path: nextPath(prev),
        terms: [],
        depth: prev?.depth ?? 0,
        atCeiling: false,
        direction,
      }));

      try {
        const res = await explainTerm(s.sessionId, term, termId);
        setSeen((prev) => ({
          ...prev,
          [res.term_id || res.term.toLowerCase()]: res.explanation,
        }));
        setPanel((prev) => ({
          term: res.term,
          termId: res.term_id,
          explanation: res.explanation,
          loading: false,
          error: null,
          trail: res.trail,
          // Stamp the real id and canonical name onto the step we optimistically
          // pushed, so a later breadcrumb click resolves the right node.
          path: (prev?.path ?? []).map((p, i, all) =>
            i === all.length - 1
              ? { term_id: res.term_id ?? "", term: res.term, depth: res.depth }
              : p,
          ),
          terms: res.terms,
          depth: res.depth,
          atCeiling: res.at_ceiling,
          direction,
        }));
      } catch (e) {
        // A failure here must never disturb the page behind it — the panel
        // shows a retry and the prose is untouched.
        setPanel((prev) => ({
          term,
          termId,
          explanation: "",
          loading: false,
          error: e instanceof Error ? e.message : "Something went wrong.",
          trail: prev?.trail ?? [],
          path: nextPath(prev),
          terms: [],
          depth: prev?.depth ?? 0,
          atCeiling: false,
          direction,
        }));
      }
    },
    [s.sessionId],
  );

  /** Jump to any ancestor via the breadcrumb. Enters from the left. */
  const goToTrailStep = useCallback(
    (step: TrailStep) => askAboutTerm(step.term, step.term_id, "back", "crumb"),
    [askAboutTerm],
  );

  const narrow = useNarrow();
  const [bookHover, setBookHover] = useState(false);
  /* MotionConfig below disables transform and layout animation for a reader
     who asked for less motion, but it does not touch `filter` — so the blur
     this phase animates through has to be guarded by hand. */
  const still = useReducedMotion();

  useEffect(() => hydratePreferences(), []);

  const cosmic = s.phase !== "reading";
  const cosmicPhase =
    s.phase === "discover" || s.phase === "seeding" || s.phase === "clarify" || s.phase === "growing"
      ? s.phase
      : "away";

  // EXPLORE keeps the starfield as its ground — the scene itself withdraws
  // the book and the vortex, so nothing competes with the tree.
  const canvasHidden = false;

  /* Transform and layout animation is disabled outright for a reader who asked
     for less motion. Doing it at the root rather than per-component means a new
     screen inherits the behaviour instead of having to remember it. */
  // Nothing renders until the session has been checked — see above.
  if (isLoading || !isAuthenticated) return null;

  // The welcome experience owns the screen until the user enters. The main
  // app mounts fresh after it, so the cosmos entrance plays on the other
  // side of the portal transition rather than under it.
  if (showWelcome) {
    return (
      <MotionConfig reducedMotion="user">
        <WelcomeExperience
          userName={user?.name || user?.email?.split("@")[0] || "Explorer"}
          onComplete={() => setShowWelcome(false)}
        />
      </MotionConfig>
    );
  }

  return (
    <MotionConfig reducedMotion="user">
      <div className="app" data-phase={s.phase}>
        <AnimatePresence>
          {cosmic && (
            <motion.div
              key="cosmos"
              className="cosmos-stack"
              initial="gone"
              animate="here"
              exit="gone"
              variants={COSMOS}
            >
              <div
                className="cosmos-layer"
                data-hidden={canvasHidden}
                data-dim={s.phase === "clarify" || s.phase === "growing" || s.phase === "explore"}
              >
                <CosmosCanvas
                  phase={cosmicPhase}
                  onBookHover={setBookHover}
                  onBookSelect={() => document.getElementById("topic")?.focus()}
                />
              </div>
              {/* Its own variant, so the vignette opens outward rather than
                  simply dimming with everything else. */}
              <motion.div className="veil" variants={VEIL} />
              {s.phase !== "explore" && (
                <div
                  className="scrim"
                  data-strong={s.phase === "clarify" || s.phase === "growing" || s.phase === "seeding"}
                />
              )}
            </motion.div>
          )}
        </AnimatePresence>

        {/* Outside the receding stack on purpose: an animating ancestor would
            trap the cursor in its stacking context, and the drawn cursor has to
            stay above everything. It belongs to the cosmic world, so it leaves
            with it rather than fading. */}
        {cosmic && (
          <Cursor enabled override={bookHover && s.phase === "discover" ? "Open" : null} />
        )}

        {cosmic && (
          <header className="chrome">
            <div className="chrome-mark">
              <span className="glyph" aria-hidden="true" />
              <span className="wordmark">Think Tree</span>
            </div>
            <div className="chrome-actions">
              {s.phase !== "discover" && (
                <button className="chrome-action" type="button" onClick={s.restart}>
                  Start over
                </button>
              )}
              <button
                className="chrome-action"
                type="button"
                onClick={async () => {
                  await signOut();
                  router.replace("/login");
                }}
              >
                Sign out
              </button>
            </div>
          </header>
        )}

        <AnimatePresence mode="wait">
          {s.phase === "discover" && (
            <div className="stage" key="discover">
              <Hero
                value={s.topic}
                disabled={s.busy}
                onChange={s.setTopic}
                onSubmit={() => s.begin(s.topic)}
              />
              <LearningMemoryPanel />
            </div>
          )}

          {s.phase === "seeding" && (
            <motion.p
              key="seed"
              className="seed-topic"
              initial={still ? { opacity: 0 } : { opacity: 0, scale: 0.94, filter: "blur(14px)" }}
              animate={still ? { opacity: 1 } : { opacity: 1, scale: 1, filter: "blur(0px)" }}
              exit={still ? { opacity: 0 } : { opacity: 0, scale: 0.97, filter: "blur(10px)" }}
              transition={{ duration: still ? 0.2 : 1.3, ease: [0.16, 1, 0.3, 1] }}
            >
              {s.topic}
            </motion.p>
          )}

          {s.phase === "clarify" && (
            <div className="stage" key="clarify">
              <Clarify
                topic={s.topic}
                questions={s.questions}
                levels={s.levels}
                objective={s.objective}
                level={s.level}
                freeText={s.freeText}
                busy={s.busy}
                onObjective={s.setObjective}
                onLevel={s.setLevel}
                onFreeText={s.setFreeText}
                onSubmit={s.generate}
              />
            </div>
          )}

          {s.phase === "growing" && (
            <div className="stage" key="growing">
              <Growth topic={s.activeId && s.tree ? s.tree.nodes[s.activeId].label : s.topic} stage={s.growthStage} />
            </div>
          )}

          {s.phase === "explore" && s.tree && (
            narrow ? (
              <Journey key="journey" tree={s.tree} visited={s.visited} onOpen={s.open} />
            ) : (
              <KnowledgeTree key="tree" tree={s.tree} visited={s.visited} onOpen={s.open} />
            )
          )}

        </AnimatePresence>

        <AnimatePresence>
          {s.phase === "reading" && s.lesson && (
            <Reader
              key={`read-${s.lesson.nodeId}`}
              title={s.lesson.title}
              blocks={s.lesson.blocks}
              mode={s.readerMode}
              fontScale={s.fontScale}
              canGoDeeper={s.lesson.deeper.length > 1}
              onBack={s.toTree}
              onMode={s.setReaderMode}
              onFont={s.adjustFont}
              onDeeper={s.deeper}
              terms={terms}
              activeTerm={panel?.term ?? null}
              onTerm={askAboutTerm}
              articleRef={articleRef}
              selecting={selectorOn}
            />
          )}
        </AnimatePresence>

        {s.phase === "reading" && (
          <>
            <div className="reader-rail">
              <Selector
                enabled={selectorOn}
                onToggle={() => setSelectorOn((v) => !v)}
                rootRef={articleRef}
                documentId={s.lesson?.nodeId ?? null}
                onExplain={askForExplanation}
              />
              <TreeModeToggle
                open={treeOpen}
                count={treeNodes.length}
                onToggle={() => setTreeOpen((v) => !v)}
              />
            </div>
            <TermTreeMode
              open={treeOpen}
              topic={s.topic || ""}
              sessionId={s.sessionId}
              nodes={treeNodes}
              onClose={() => setTreeOpen(false)}
              onOpen={(termId, term) => {
                // Opening from the map closes it: the explanation is the thing
                // the reader asked for, and leaving the map over it would bury
                // the answer under the index.
                setTreeOpen(false);
                askAboutTerm(term, termId, "deeper", "jump");
              }}
            />
          </>
        )}

        <TermPanel
          state={panel}
          onClose={() => setPanel(null)}
          onRetry={() =>
            panel && askAboutTerm(panel.term, panel.termId, "deeper", "crumb")
          }
          onTerm={(term, termId) => askAboutTerm(term, termId, "deeper", "panel")}
          onTrail={goToTrailStep}
          view={s.panelView}
          onView={s.setPanelView}
          seen={seen}
        />

        <ExplanationPanel
          state={explain}
          onClose={() => {
            explainAbort.current?.abort();
            setExplain(null);
          }}
          onRetry={() =>
            lastExplained.current && askForExplanation(lastExplained.current)
          }
        />

        {s.phase === "explore" && s.tree && !narrow && (
          <div className="tree-hud">
            <p className="meta">Your knowledge tree</p>
            <p className="title">{s.tree.nodes[s.tree.rootId].label}</p>
            <p className="meta">Click a node to read it</p>
          </div>
        )}

        <AnimatePresence>
          {s.error && (
            <motion.div
              className="notice"
              role="alert"
              initial={{ opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: 10 }}
              transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
            >
              <span>{s.error}</span>
              <button type="button" onClick={s.dismissError}>
                Dismiss
              </button>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </MotionConfig>
  );
}
