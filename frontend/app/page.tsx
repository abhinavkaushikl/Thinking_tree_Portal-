"use client";

/**
 * The journey, assembled.
 *
 * One route, six phases, three environments. The cosmic canvas mounts for
 * DISCOVER and EXPLORE and unmounts entirely for READ — the separation
 * the brief asks for is enforced here, not by hiding things with CSS.
 */

import dynamic from "next/dynamic";
import { AnimatePresence, motion } from "framer-motion";
import { useEffect, useState } from "react";

import { Clarify } from "@/components/Clarify";
import { Cursor } from "@/components/Cursor";
import { Growth } from "@/components/Growth";
import { Hero } from "@/components/Hero";
import { Journey } from "@/components/tree/Journey";
import { KnowledgeTree } from "@/components/tree/KnowledgeTree";
import { Reader } from "@/components/reader/Reader";
import { hydratePreferences, useJourney } from "@/lib/store";

/* WebGL never runs on the server, and the bundle shouldn't reach a reader
   who only ever opens a lesson. */
const CosmosCanvas = dynamic(
  () => import("@/components/cosmos/CosmosCanvas").then((m) => m.CosmosCanvas),
  { ssr: false },
);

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
  const narrow = useNarrow();
  const [bookHover, setBookHover] = useState(false);

  useEffect(() => hydratePreferences(), []);

  const cosmic = s.phase !== "reading";
  const cosmicPhase =
    s.phase === "discover" || s.phase === "seeding" || s.phase === "clarify" || s.phase === "growing"
      ? s.phase
      : "away";

  // EXPLORE keeps the starfield as its ground — the scene itself withdraws
  // the book and the vortex, so nothing competes with the tree.
  const canvasHidden = false;

  return (
    <div className="app" data-phase={s.phase}>
      {cosmic && (
        <>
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
          <div className="veil" />
          {s.phase !== "explore" && (
            <div
              className="scrim"
              data-strong={s.phase === "clarify" || s.phase === "growing" || s.phase === "seeding"}
            />
          )}
          <Cursor enabled override={bookHover && s.phase === "discover" ? "Open" : null} />
        </>
      )}

      {cosmic && (
        <header className="chrome">
          <div className="chrome-mark">
            <span className="glyph" aria-hidden="true" />
            <span className="wordmark">Think Tree</span>
          </div>
          {s.phase !== "discover" && (
            <button className="chrome-action" type="button" onClick={s.restart}>
              Start over
            </button>
          )}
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
          </div>
        )}

        {s.phase === "seeding" && (
          <motion.p
            key="seed"
            className="seed-topic"
            initial={{ opacity: 0, scale: 0.94, filter: "blur(14px)" }}
            animate={{ opacity: 1, scale: 1, filter: "blur(0px)" }}
            exit={{ opacity: 0, scale: 0.97, filter: "blur(10px)" }}
            transition={{ duration: 1.3, ease: [0.16, 1, 0.3, 1] }}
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
          />
        )}
      </AnimatePresence>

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
  );
}
