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

  useEffect(() => {
    let active = true;
    void Promise.all([api.learningSummary(), api.learningRecommendations()])
      .then(([nextSummary, nextRecommendations]) => {
        if (!active) return;
        setSummary(nextSummary);
        setRecommendations(nextRecommendations);
      })
      .catch(() => {
        // The learning surface remains usable when memory is unavailable.
      });
    return () => {
      active = false;
    };
  }, []);

  if (!summary && recommendations.length === 0) return null;

  return (
    <aside className="memory-panel" aria-label="Your learning memory">
      <div className="memory-heading">
        <span className="memory-kicker">Your path</span>
        <span className="memory-count">{summary?.session_count ?? 0} journeys</span>
      </div>
      {summary?.recent.length ? (
        <section className="memory-section">
          <h2>Recently explored</h2>
          <div className="memory-list">
            {summary.recent.slice(0, 4).map((concept) => (
              <div className="memory-item" key={concept.name}>
                <span>{concept.name}</span>
                <small>{concept.status}</small>
              </div>
            ))}
          </div>
        </section>
      ) : null}
      {recommendations.length ? (
        <section className="memory-section">
          <h2>Worth revisiting</h2>
          <div className="memory-list">
            {recommendations.slice(0, 3).map((recommendation) => (
              <div className="memory-item" key={recommendation.concept}>
                <span>{recommendation.concept}</span>
                <small>{recommendation.reason}</small>
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </aside>
  );
}
