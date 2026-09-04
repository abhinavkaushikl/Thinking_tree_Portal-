"use client";

/**
 * The vortex: a shader plane behind the book.
 *
 * Polar-warped fbm, sheared so the noise winds inward faster near the
 * centre — that differential rotation is what reads as an accretion disc
 * rather than a spinning texture. The core is punched out so it stays a
 * hole, not a bright spot.
 */

import { useFrame } from "@react-three/fiber";
import { useMemo, useRef } from "react";
import * as THREE from "three";

const vertexShader = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const fragmentShader = /* glsl */ `
  precision highp float;

  uniform float uTime;
  uniform float uSpin;      // rotation rate, springs up while generating
  uniform float uHeat;      // 0 at rest .. 1 while the book is writing
  uniform vec3  uTeal;
  uniform vec3  uViolet;
  uniform vec3  uRose;

  varying vec2 vUv;

  float hash(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
  }

  float noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(
      mix(hash(i + vec2(0.0, 0.0)), hash(i + vec2(1.0, 0.0)), u.x),
      mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), u.x),
      u.y
    );
  }

  float fbm(vec2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 5; i++) {
      v += a * noise(p);
      p *= 2.02;
      a *= 0.5;
    }
    return v;
  }

  void main() {
    vec2 p = vUv * 2.0 - 1.0;
    float r = length(p);
    if (r > 1.0) discard;

    float a = atan(p.y, p.x);

    // Keplerian shear: inner radii sweep round faster than outer ones.
    float shear = uSpin * uTime * (0.30 / max(r, 0.10));
    vec2 warped = vec2(a * 1.6 + shear + r * 5.5, r * 2.6 - uTime * 0.05 * uSpin);

    float disc = fbm(warped);
    disc = pow(disc, 1.7);

    // A second, slower layer keeps the arms from looking like one texture.
    float veil = fbm(warped * 0.45 + vec2(0.0, uTime * 0.02));

    vec3 col = mix(uViolet, uTeal, smoothstep(0.25, 0.85, disc));
    col = mix(col, uRose, smoothstep(0.55, 1.0, veil) * 0.35);

    // Radial envelope: a wide dark core for the headline to sit in, a
    // bright shoulder outside it, then nothing.
    float core  = smoothstep(0.26, 0.50, r);
    float outer = 1.0 - smoothstep(0.54, 1.0, r);
    float body  = core * outer;

    // The photon ring at the edge of the hole.
    float ring = exp(-pow((r - 0.325) * 22.0, 2.0));

    float alpha = body * (disc * 0.90 + 0.05) * (0.34 + uHeat * 0.44);
    alpha += ring * (0.13 + uHeat * 0.20);
    alpha = clamp(alpha, 0.0, 1.0);

    col += vec3(0.42, 0.62, 0.72) * ring * 0.5;

    gl_FragColor = vec4(col * (0.58 + uHeat * 0.46), alpha);
  }
`;

export function Vortex({
  position,
  scale,
  spinRef,
  heatRef,
}: {
  position: [number, number, number];
  scale: number;
  spinRef: React.MutableRefObject<number>;
  heatRef: React.MutableRefObject<number>;
}) {
  const material = useRef<THREE.ShaderMaterial>(null);

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uSpin: { value: 1 },
      uHeat: { value: 0 },
      uTeal: { value: new THREE.Color("#6fe3d6") },
      uViolet: { value: new THREE.Color("#5b4f9e") },
      uRose: { value: new THREE.Color("#c98bb0") },
    }),
    [],
  );

  useFrame((_, dt) => {
    const m = material.current;
    if (!m) return;
    m.uniforms.uTime.value += dt;
    m.uniforms.uSpin.value = spinRef.current;
    m.uniforms.uHeat.value = heatRef.current;
  });

  return (
    <mesh position={position} scale={scale} renderOrder={-2}>
      <planeGeometry args={[1, 1, 1, 1]} />
      <shaderMaterial
        ref={material}
        uniforms={uniforms}
        vertexShader={vertexShader}
        fragmentShader={fragmentShader}
        transparent
        depthWrite={false}
        blending={THREE.AdditiveBlending}
      />
    </mesh>
  );
}
