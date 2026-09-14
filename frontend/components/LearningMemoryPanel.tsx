"use client";

import { useEffect, useState } from "react";
import {
  api,
  type LearningRecommendation,
  type LearningSummary,
} from "@/lib/api";

export function LearningMemoryPanel() {
  const [summary, setSummary] = useState<LearningSummary | null>(null);
  const [recommendations, setRecommendations] = useState<LearningRecommendation[]>([]);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let active = true;
    void Promise.all([api.learningSummary(), api.learningRecommendations()])
      .then(([nextSummary, nextRecommendations]) => {
        if (!active) return;
        setSummary(nextSummary);
        setRecommendations(nextRecommendations);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  if (!summary && recommendations.length === 0) return null;

  return (
    <>
      <button
        className="memory-toggle"
        onClick={() => setOpen((v) => !v)}
        aria-label={open ? "Close learning memory" : "Open learning memory"}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          {open ? (
            <polyline points="6 9 12 15 18 9" />
          ) : (
            <polyline points="18 15 12 9 6 15" />
          )}
        </svg>
      </button>

      {open && (
        <aside className="memory-panel" aria-label="Your learning memory">
          {summary?.recent.length ? (
            <section className="memory-section">
              <h2>Recently explored</h2>
              <div className="memory-list">
                {summary.recent.slice(0, 4).map((concept) => (
                  <div className="memory-item" key={concept.name}>
                    <span>{concept.name}</span>
                  </div>
                ))}
              </div>
            </section>
          ) : null}
          {recommendations.length ? (
            <section className="memory-section">
              <h2>Recommendations</h2>
              <div className="memory-list">
                {recommendations.slice(0, 3).map((recommendation) => (
                  <div className="memory-item" key={recommendation.concept}>
                    <span>{recommendation.concept}</span>
                  </div>
                ))}
              </div>
            </section>
          ) : null}
        </aside>
      )}
    </>
  );
}
