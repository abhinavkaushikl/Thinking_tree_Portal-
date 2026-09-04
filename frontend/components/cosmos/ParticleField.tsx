"use client";

/**
 * Knowledge leaving the book and falling into the vortex.
 *
 * Real integration, not a keyframed drift. Every particle carries
 * velocity and is subject to five forces:
 *
 *   attraction   toward the singularity, ~1/d
 *   swirl        tangential, so it orbits instead of falling straight in
 *   turbulence   a cheap curl field, so no two paths are identical
 *   friction     exponential decay, so the field settles when left alone
 *   the pointer  repulsion scaled by how fast the hand is moving
 *
 * Fast movement shoves the field hard; slow movement barely disturbs it
 * and it eases back into the flow on its own.
 */

import { useFrame, useThree } from "@react-three/fiber";
import { useMemo, useRef } from "react";
import * as THREE from "three";
import type { PointerState } from "@/lib/physics";

const vertexShader = /* glsl */ `
  uniform float uPixelRatio;
  attribute float aSize;
  attribute float aEnergy;
  varying float vEnergy;

  void main() {
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mv;
    vEnergy = aEnergy;
    // Particles brighten and swell as they accelerate inward.
    gl_PointSize = aSize * uPixelRatio * (1.0 + aEnergy * 0.9) * (150.0 / -mv.z);
  }
`;

const fragmentShader = /* glsl */ `
  varying float vEnergy;

  void main() {
    vec2 c = gl_PointCoord - 0.5;
    float d = length(c);
    if (d > 0.5) discard;
    float core = exp(-d * d * 22.0);

    vec3 warm  = vec3(0.62, 0.92, 0.87);   // leaving the page
    vec3 mid   = vec3(0.55, 0.78, 0.95);
    vec3 deep  = vec3(0.62, 0.45, 0.85);   // caught by the vortex

    vec3 col = mix(warm, mid, smoothstep(0.0, 0.5, vEnergy));
    col = mix(col, deep, smoothstep(0.5, 1.0, vEnergy));

    // Bright through the middle of the journey, extinguished at the rim
    // of the hole — otherwise every particle ends up in one hot pixel.
    float life = smoothstep(0.0, 0.22, vEnergy) * (1.0 - smoothstep(0.72, 1.0, vEnergy));
    gl_FragColor = vec4(col, core * life * 0.20);
  }
`;

export function ParticleField({
  count,
  origin,
  hole,
  pointer,
  heatRef,
  reduced,
}: {
  count: number;
  origin: THREE.Vector3;
  hole: React.MutableRefObject<THREE.Vector3>;
  pointer: React.MutableRefObject<PointerState>;
  heatRef: React.MutableRefObject<number>;
  reduced: boolean;
}) {
  const material = useRef<THREE.ShaderMaterial>(null);
  const { camera } = useThree();

  const sim = useMemo(() => {
    const position = new Float32Array(count * 3);
    const velocity = new Float32Array(count * 3);
    const energy = new Float32Array(count);
    const size = new Float32Array(count);
    const seed = new Float32Array(count);

    for (let i = 0; i < count; i++) {
      size[i] = 0.30 + Math.random() * 0.85;
      seed[i] = Math.random() * 100;
      // Stagger the initial state so the field is already flowing on the
      // first frame instead of erupting from the book all at once.
      spawn(position, velocity, energy, i, origin, Math.random());
    }
    return { position, velocity, energy, size, seed };
  }, [count, origin]);

  const geometry = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(sim.position, 3));
    g.setAttribute("aSize", new THREE.BufferAttribute(sim.size, 1));
    g.setAttribute("aEnergy", new THREE.BufferAttribute(sim.energy, 1));
    return g;
  }, [sim]);

  const uniforms = useMemo(() => ({ uPixelRatio: { value: 1 } }), []);

  // Scratch vectors — allocating inside the loop would garbage-collect
  // us to death at 2600 particles a frame.
  const mouseWorld = useRef(new THREE.Vector3());
  const plane = useMemo(() => new THREE.Plane(new THREE.Vector3(0, 0, 1), 0), []);
  const ray = useMemo(() => new THREE.Raycaster(), []);
  const ndc = useMemo(() => new THREE.Vector2(), []);

  useFrame((state, rawDt) => {
    const m = material.current;
    if (!m) return;
    m.uniforms.uPixelRatio.value = Math.min(state.gl.getPixelRatio(), 2);

    const dt = Math.min(rawDt, 1 / 30);
    const heat = heatRef.current;
    const p = pointer.current;

    // Where the pointer actually is in the particles' world.
    ndc.set(p.nx, -p.ny);
    ray.setFromCamera(ndc, camera);
    ray.ray.intersectPlane(plane, mouseWorld.current);

    // A flick disturbs hard; a drift barely registers.
    const push = p.inside ? Math.min(p.speed / 900, 1.6) : 0;

    const { position, velocity, energy, seed } = sim;
    const h = hole.current;
    const pull = 7.4 * (1 + heat * 1.6);
    const spin = 2.4 * (1 + heat * 1.1);
    const drag = Math.exp(-dt * (reduced ? 4.2 : 0.42));

    for (let i = 0; i < count; i++) {
      const i3 = i * 3;
      let px = position[i3];
      let py = position[i3 + 1];
      let pz = position[i3 + 2];

      let dx = h.x - px;
      let dy = h.y - py;
      let dz = h.z - pz;
      const dist = Math.hypot(dx, dy, dz) || 0.001;
      dx /= dist; dy /= dist; dz /= dist;

      // 1. attraction, softened near the centre so nothing goes ballistic
      const g = pull / Math.max(dist * 0.55, 0.9);
      let vx = velocity[i3] + dx * g * dt;
      let vy = velocity[i3 + 1] + dy * g * dt;
      let vz = velocity[i3 + 2] + dz * g * dt;

      // 2. swirl: tangential component around the hole's axis
      const s = (spin / Math.max(dist, 1.1)) * dt * 1.7;
      vx += -dy * s;
      vy += dx * s;

      // 3. turbulence: two offset trig fields stand in for curl noise at
      //    a fraction of the cost, and read the same in motion
      const t = state.clock.elapsedTime * 0.55 + seed[i];
      const turb = 0.46 * dt;
      vx += Math.sin(py * 1.7 + t) * turb;
      vy += Math.cos(px * 1.5 - t * 0.8) * turb;
      vz += Math.sin(px * 1.1 + py * 0.9 + t * 0.6) * turb * 0.6;

      // 4. the hand
      if (push > 0) {
        const mx = px - mouseWorld.current.x;
        const my = py - mouseWorld.current.y;
        const md = Math.hypot(mx, my);
        if (md < 3.4) {
          const f = ((3.4 - md) / 3.4) * push * 16 * dt;
          vx += (mx / (md || 0.001)) * f;
          vy += (my / (md || 0.001)) * f;
        }
      }

      // 5. friction
      vx *= drag; vy *= drag; vz *= drag;

      px += vx * dt;
      py += vy * dt;
      pz += vz * dt;

      const speed = Math.hypot(vx, vy, vz);
      // Energy drives colour and size: 0 at the page, 1 at the horizon.
      energy[i] += ((1 - Math.min(dist / 11, 1)) * 0.7 + Math.min(speed / 7, 1) * 0.3 - energy[i]) * Math.min(dt * 4, 1);

      if (dist < 2.6 || py > h.y + 5 || Math.abs(px) > 26) {
        spawn(position, velocity, energy, i, origin, 0);
        continue;
      }

      position[i3] = px; position[i3 + 1] = py; position[i3 + 2] = pz;
      velocity[i3] = vx; velocity[i3 + 1] = vy; velocity[i3 + 2] = vz;
    }

    geometry.attributes.position.needsUpdate = true;
    geometry.attributes.aEnergy.needsUpdate = true;
  });

  return (
    <points geometry={geometry} frustumCulled={false}>
      <shaderMaterial
        ref={material}
        uniforms={uniforms}
        vertexShader={vertexShader}
        fragmentShader={fragmentShader}
        transparent
        depthWrite={false}
        blending={THREE.AdditiveBlending}
      />
    </points>
  );
}

/** Reintroduce a particle at the book's gutter, optionally part-way
 *  along its journey so the field starts full rather than empty. */
function spawn(
  position: Float32Array,
  velocity: Float32Array,
  energy: Float32Array,
  i: number,
  origin: THREE.Vector3,
  progress: number,
) {
  const i3 = i * 3;
  const along = (Math.random() - 0.5) * 2.6;      // across the open spread
  const rise = 0.4 + progress * 8.0;

  position[i3] = origin.x + along * (1 - progress * 0.55) + (Math.random() - 0.5) * 0.3;
  position[i3 + 1] = origin.y + rise + Math.random() * 0.25;
  position[i3 + 2] = origin.z + (Math.random() - 0.5) * 0.8;

  velocity[i3] = (Math.random() - 0.5) * 0.55;
  velocity[i3 + 1] = 3.1 + Math.random() * 2.0;
  velocity[i3 + 2] = (Math.random() - 0.5) * 0.35;

  energy[i] = progress * 0.4;
}
