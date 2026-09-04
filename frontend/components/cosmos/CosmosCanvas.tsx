"use client";

/**
 * The DISCOVER environment.
 *
 * Camera, stars, vortex, particles and book, plus the bloom that ties
 * them into one light. Mounted only while the cosmic modes are on screen
 * — the reading page unmounts this entirely rather than hiding it, so a
 * long reading session costs nothing in GPU or battery.
 */

import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Bloom, EffectComposer, Vignette } from "@react-three/postprocessing";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { Spring, prefersReducedMotion, type PointerState } from "@/lib/physics";
import { usePointer } from "@/lib/pointer";
import { Book } from "./Book";
import { ParticleField } from "./ParticleField";
import { Starfield } from "./Starfield";
import { Vortex } from "./Vortex";

export type CosmicPhase = "discover" | "seeding" | "clarify" | "growing" | "away";

const HOLE = new THREE.Vector3(0, 1.7, -9);
const BOOK_MOUTH = new THREE.Vector3(0, -2.6, 0.1);

function Scene({
  phase,
  pointer,
  reduced,
  onBookHover,
  onBookSelect,
}: {
  phase: CosmicPhase;
  pointer: React.MutableRefObject<PointerState>;
  reduced: boolean;
  onBookHover: (hovering: boolean) => void;
  onBookSelect: () => void;
}) {
  const { size, camera } = useThree();

  const heatRef = useRef(0);
  const spinRef = useRef(1);
  const openRef = useRef(0);
  const sinkRef = useRef(0);
  const holeRef = useRef(HOLE.clone());

  // Phase drives three springs rather than three transitions, so an
  // interrupted journey (an error mid-generate) unwinds smoothly.
  const heat = useRef(new Spring(0, { stiffness: 26, damping: 11 }));
  const spin = useRef(new Spring(1, { stiffness: 20, damping: 9 }));
  const open = useRef(new Spring(0, { stiffness: 30, damping: 12 }));
  const sink = useRef(new Spring(0, { stiffness: 22, damping: 10 }));
  const camX = useRef(new Spring(0, { stiffness: 30, damping: 12 }));
  const camY = useRef(new Spring(0, { stiffness: 30, damping: 12 }));
  const camZ = useRef(new Spring(12.6, { stiffness: 24, damping: 11 }));

  useEffect(() => {
    const writing = phase === "seeding" || phase === "growing";
    const away = phase === "away";
    heat.current.set(writing ? 1 : phase === "clarify" ? 0.35 : 0.06);
    spin.current.set(writing ? 3.4 : phase === "clarify" ? 1.7 : 1);
    open.current.set(phase === "discover" ? 0 : 1);
    // In EXPLORE the book and the vortex leave the frame entirely; only
    // the stars stay, as the ground for the tree.
    sink.current.set(away ? 16 : phase === "discover" ? 0 : 2.6);
    // The camera pushes in as the journey deepens, and pulls back out on
    // the way to the tree.
    camZ.current.set(phase === "discover" ? 11.8 : phase === "clarify" ? 11.2 : 10.2);
    camY.current.set(phase === "discover" ? 2.6 : 3.2);
  }, [phase]);

  const isNarrow = size.width < 760;
  const particleCount = reduced ? 350 : isNarrow ? 700 : 1900;
  const starCount = reduced ? 400 : isNarrow ? 700 : 1500;

  useFrame((_, dt) => {
    heatRef.current = heat.current.step(dt);
    spinRef.current = spin.current.step(dt);
    openRef.current = open.current.step(dt);
    sinkRef.current = sink.current.step(dt);

    // Camera parallax: the world shifts against the pointer, which is what
    // makes a flat canvas read as depth.
    const p = pointer.current;
    camX.current.set(p.nx * 0.85);
    camera.position.x = camX.current.step(dt);
    camera.position.y = camY.current.step(dt) - p.ny * 0.5;
    camera.position.z = camZ.current.step(dt);
    camera.lookAt(0, -1.35 + heatRef.current * 0.5, -1.6);
  });

  return (
    <>
      <color attach="background" args={["#010208"]} />
      <fog attach="fog" args={["#010208", 13, 62]} />

      <Starfield count={starCount} holeRef={holeRef} />
      {phase !== "away" && (
        <>
          <Vortex position={[HOLE.x, HOLE.y, HOLE.z]} scale={26} spinRef={spinRef} heatRef={heatRef} />
          <ParticleField
            count={particleCount}
            origin={BOOK_MOUTH}
            hole={holeRef}
            pointer={pointer}
            heatRef={heatRef}
            reduced={reduced}
          />
        </>
      )}
      <Book
        pointer={pointer}
        heatRef={heatRef}
        openRef={openRef}
        sinkRef={sinkRef}
        onHover={onBookHover}
        onSelect={onBookSelect}
      />

      {!reduced && (
        <EffectComposer enableNormalPass={false} multisampling={0}>
          <Bloom intensity={0.72} luminanceThreshold={0.62} luminanceSmoothing={0.32} mipmapBlur radius={0.62} />
          <Vignette offset={0.28} darkness={0.62} eskil={false} />
        </EffectComposer>
      )}
    </>
  );
}

export function CosmosCanvas({
  phase,
  onBookHover,
  onBookSelect,
}: {
  phase: CosmicPhase;
  onBookHover: (hovering: boolean) => void;
  onBookSelect: () => void;
}) {
  const pointer = usePointer();
  const [reduced, setReduced] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduced(mq.matches);
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  const gl = useMemo(
    () => ({ antialias: false, powerPreference: "high-performance" as const, alpha: false }),
    [],
  );

  return (
    <Canvas
      dpr={[1, 2]}
      gl={gl}
      camera={{ fov: 48, position: [0, 2.3, 12.6], near: 0.1, far: 140 }}
      frameloop={prefersReducedMotion() ? "demand" : "always"}
    >
      <Scene
        phase={phase}
        pointer={pointer}
        reduced={reduced}
        onBookHover={onBookHover}
        onBookSelect={onBookSelect}
      />
    </Canvas>
  );
}
