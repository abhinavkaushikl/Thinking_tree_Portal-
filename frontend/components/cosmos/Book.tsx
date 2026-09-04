"use client";

/**
 * The book.
 *
 * Two parametric page surfaces that sag away from a lit spine, on a stack
 * of leaves, with a procedural paper texture — no asset to load, and it
 * scales to any pixel ratio.
 *
 * It is never still: a slow buoyant float, a spring lean toward the
 * pointer, and a bigger spring that lifts and opens it when the topic is
 * submitted. All interruptible.
 */

import { useFrame } from "@react-three/fiber";
import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { Spring, type PointerState } from "@/lib/physics";

/* ------------------------------------------------------------- geometry */

/**
 * A page as a height field: it falls away from the spine (u²) and curls
 * up slightly at the fore-edge, with a shallow cross-wise bow so the
 * paper never reads as a flat plane.
 */
function pageGeometry(width: number, height: number, side: 1 | -1, segments = 26) {
  const positions: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];

  for (let iy = 0; iy <= segments; iy++) {
    const v = iy / segments;
    const z = (v - 0.5) * height;
    for (let ix = 0; ix <= segments; ix++) {
      const u = ix / segments;
      const x = side * u * width;

      const sag = -0.46 * u * u;                     // droop away from the spine
      const lift = 0.06 * Math.pow(u, 5);            // fore-edge curls back up
      const bow = 0.06 * Math.cos((v - 0.5) * Math.PI * 2) * u;
      const ripple = 0.012 * Math.sin(v * 9.0 + u * 3.0) * u;

      positions.push(x, sag + lift + bow + ripple, z);
      uvs.push(side === 1 ? u : 1 - u, v);
    }
  }

  const row = segments + 1;
  for (let iy = 0; iy < segments; iy++) {
    for (let ix = 0; ix < segments; ix++) {
      const a = iy * row + ix;
      const b = a + 1;
      const c = a + row;
      const d = c + 1;
      // Wind each half consistently or one page renders inside-out.
      if (side === 1) indices.push(a, c, b, b, c, d);
      else indices.push(a, b, c, b, d, c);
    }
  }

  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  g.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  g.setIndex(indices);
  g.computeVertexNormals();
  return g;
}

/** Warm paper with the suggestion of type — legible as a book at a
 *  glance, unreadable up close, which is exactly what it should be. */
function paperTexture() {
  const size = 512;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const ctx = c.getContext("2d");
  if (!ctx) return null;

  ctx.fillStyle = "#a8977a";
  ctx.fillRect(0, 0, size, size);

  // Fibre: low-amplitude noise keeps the surface from banding under bloom.
  const img = ctx.getImageData(0, 0, size, size);
  for (let i = 0; i < img.data.length; i += 4) {
    const n = (Math.random() - 0.5) * 16;
    img.data[i] += n;
    img.data[i + 1] += n * 0.94;
    img.data[i + 2] += n * 0.8;
  }
  ctx.putImageData(img, 0, 0);

  // Text block: broken dashes, ragged right, with a wider margin at the
  // spine edge. Two columns of "figures" break the rhythm.
  ctx.fillStyle = "rgba(58, 46, 28, .52)";
  const top = 74;
  const lineGap = 11.5;
  for (let y = top; y < size - 70; y += lineGap) {
    let x = 78;
    const right = 434 - Math.random() * 48;
    while (x < right) {
      const w = 8 + Math.random() * 30;
      if (x + w > right) break;
      ctx.fillRect(x, y, w, 2.1);
      x += w + 5 + Math.random() * 4;
    }
  }

  // A small diagram, because the reference image has one.
  ctx.strokeStyle = "rgba(58, 46, 30, .5)";
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.arc(256, 250, 46, 0, Math.PI * 2);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(256, 250, 27, 0, Math.PI * 2);
  ctx.stroke();
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2;
    ctx.beginPath();
    ctx.moveTo(256 + Math.cos(a) * 27, 250 + Math.sin(a) * 27);
    ctx.lineTo(256 + Math.cos(a) * 46, 250 + Math.sin(a) * 46);
    ctx.stroke();
  }

  // Age at the edges.
  const vig = ctx.createRadialGradient(256, 256, 120, 256, 256, 380);
  vig.addColorStop(0, "rgba(120, 92, 48, 0)");
  vig.addColorStop(1, "rgba(58, 42, 20, .62)");
  ctx.fillStyle = vig;
  ctx.fillRect(0, 0, size, size);

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  return tex;
}

/* ---------------------------------------------------------------- book */

export function Book({
  pointer,
  heatRef,
  openRef,
  sinkRef,
  onHover,
  onSelect,
}: {
  pointer: React.MutableRefObject<PointerState>;
  heatRef: React.MutableRefObject<number>;
  /** 0 closed and resting, 1 lifted and blazing. */
  openRef: React.MutableRefObject<number>;
  /** How far the book has withdrawn to make room for the interface. */
  sinkRef: React.MutableRefObject<number>;
  onHover: (hovering: boolean) => void;
  onSelect: () => void;
}) {
  const group = useRef<THREE.Group>(null);
  const spineLight = useRef<THREE.PointLight>(null);
  const glow = useRef<THREE.Mesh>(null);

  /* GPU resources are created and destroyed in the same effect. Doing this
     with useMemo plus a disposal effect looks equivalent but is not: React
     runs effects twice in development, so the cleanup would dispose the
     texture the memo then hands back to the second mount — which is why
     the pages rendered as untextured white slabs. */
  const [res, setRes] = useState<{
    texture: THREE.CanvasTexture | null;
    right: THREE.BufferGeometry;
    left: THREE.BufferGeometry;
  } | null>(null);

  useEffect(() => {
    const texture = paperTexture();
    const right = pageGeometry(2.35, 3.1, 1);
    const left = pageGeometry(2.35, 3.1, -1);
    setRes({ texture, right, left });
    return () => {
      texture?.dispose();
      right.dispose();
      left.dispose();
    };
  }, []);

  // Lean and lift are springs, so a fast pointer sweep across the book
  // overshoots slightly and settles, the way a held object would.
  const leanX = useRef(new Spring(0, { stiffness: 42, damping: 12 }));
  const leanZ = useRef(new Spring(0, { stiffness: 42, damping: 12 }));
  const rise = useRef(new Spring(0, { stiffness: 34, damping: 11 }));
  const hovered = useRef(false);

  useFrame((state, dt) => {
    const g = group.current;
    if (!g) return;

    const p = pointer.current;
    const open = openRef.current;

    // Hover attraction: the book turns a little toward the cursor.
    const reach = hovered.current ? 1.6 : 1;
    leanZ.current.set(p.nx * 0.13 * reach);
    leanX.current.set(-p.ny * 0.09 * reach + 0.05);
    rise.current.set(open * 1.5 + (hovered.current ? 0.14 : 0));

    const t = state.clock.elapsedTime;
    // Buoyancy: two incommensurate periods, so it never visibly loops.
    const bob = Math.sin(t * 0.42) * 0.11 + Math.sin(t * 0.27 + 1.1) * 0.06;
    const yaw = Math.sin(t * 0.19) * 0.05;

    g.position.y = -3.7 - sinkRef.current + bob + rise.current.step(dt);
    g.rotation.x = -0.46 + leanX.current.step(dt) + Math.sin(t * 0.31) * 0.012;
    g.rotation.z = leanZ.current.step(dt);
    g.rotation.y = yaw;

    if (spineLight.current) {
      // The spine breathes, and blazes while the book is being written.
      const flicker = 0.9 + Math.sin(t * 1.7) * 0.06 + Math.sin(t * 4.3) * 0.03;
      spineLight.current.intensity = (11 + heatRef.current * 34 + open * 15) * flicker;
    }
    if (glow.current) {
      const m = glow.current.material as THREE.MeshBasicMaterial;
      m.opacity = 0.055 + heatRef.current * 0.16 + open * 0.07;
      glow.current.scale.setScalar(1 + heatRef.current * 0.5 + Math.sin(t * 0.8) * 0.04);
    }
  });

  if (!res) return null;

  const paperProps = {
    map: res.texture ?? undefined,
    roughness: 1,
    metalness: 0,
    // A little emissive keeps the vellum readable even when the page has
    // rotated away from every light in the scene.
    emissive: new THREE.Color("#1a1c18"),
    emissiveIntensity: 1,
    side: THREE.DoubleSide as THREE.Side,
  };

  return (
    <group
      ref={group}
      position={[0, -3.7, 0]}
      scale={1.32}
      onPointerOver={(e) => {
        e.stopPropagation();
        hovered.current = true;
        onHover(true);
      }}
      onPointerOut={() => {
        hovered.current = false;
        onHover(false);
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {/* The lit crease. Everything else in the scene is lit by this. */}
      <pointLight ref={spineLight} position={[0, 0.34, 0]} color="#8ff2e6" distance={14} decay={1.7} intensity={11} />
      <ambientLight intensity={0.20} color="#48597a" />
      <directionalLight position={[1.2, 5, 4]} intensity={0.55} color="#aec4e6" />

      <mesh geometry={res.right} castShadow={false}>
        <meshStandardMaterial {...paperProps} />
      </mesh>
      <mesh geometry={res.left} castShadow={false}>
        <meshStandardMaterial {...paperProps} />
      </mesh>

      {/* The block of leaves under each open half */}
      <mesh position={[1.18, -0.60, 0]} rotation={[0, 0, -0.16]}>
        <boxGeometry args={[2.2, 0.22, 3.0]} />
        <meshStandardMaterial color="#8d7c62" roughness={1} />
      </mesh>
      <mesh position={[-1.18, -0.60, 0]} rotation={[0, 0, 0.16]}>
        <boxGeometry args={[2.2, 0.22, 3.0]} />
        <meshStandardMaterial color="#8d7c62" roughness={1} />
      </mesh>

      {/* Binding */}
      <mesh position={[0, -0.72, 0]}>
        <boxGeometry args={[0.62, 0.26, 3.15]} />
        <meshStandardMaterial color="#2e2116" roughness={0.9} />
      </mesh>

      {/* Light spilling out of the gutter, facing the camera */}
      <mesh ref={glow} position={[0, 0.42, 0]} rotation={[Math.PI / 2, 0, 0]}>
        <planeGeometry args={[0.85, 3.0]} />
        <meshBasicMaterial
          color="#8ff2e6"
          transparent
          opacity={0.16}
          blending={THREE.AdditiveBlending}
          depthWrite={false}
        />
      </mesh>
    </group>
  );
}
