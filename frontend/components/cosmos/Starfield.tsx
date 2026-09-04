"use client";

/**
 * Stars and cosmic dust.
 *
 * Static positions across three depth shells; everything else — twinkle,
 * size falloff, the dimming of stars that sit behind the vortex — happens
 * on the GPU. Parallax comes from the camera moving, not from the points.
 */

import { useFrame } from "@react-three/fiber";
import { useMemo, useRef } from "react";
import * as THREE from "three";

const vertexShader = /* glsl */ `
  uniform float uTime;
  uniform float uPixelRatio;
  uniform vec3  uHole;
  attribute float aSize;
  attribute float aPhase;
  attribute float aTint;
  varying float vAlpha;
  varying float vTint;

  void main() {
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mv;

    // Slow, uneven twinkle. Two frequencies so it never reads as a pulse.
    float tw = 0.62 + 0.38 * sin(uTime * (0.35 + aPhase * 0.9) + aPhase * 6.2831);
    tw *= 0.85 + 0.15 * sin(uTime * 0.17 + aPhase * 12.0);

    // Light falling into the hole doesn't come back out.
    float d = distance(position.xy, uHole.xy);
    float occl = smoothstep(2.0, 9.0, d);

    vAlpha = tw * occl * 0.52;
    vTint = aTint;
    gl_PointSize = aSize * uPixelRatio * (140.0 / -mv.z);
  }
`;

const fragmentShader = /* glsl */ `
  varying float vAlpha;
  varying float vTint;

  void main() {
    vec2 c = gl_PointCoord - 0.5;
    float d = length(c);
    if (d > 0.5) discard;
    // Soft core with a wide halo — a hard disc reads as a dot of dirt.
    float core = exp(-d * d * 26.0);
    vec3 warm = vec3(1.0, 0.90, 0.83);
    vec3 cool = vec3(0.78, 0.87, 1.0);
    vec3 col = mix(warm, cool, smoothstep(0.35, 0.75, vTint));
    gl_FragColor = vec4(col, core * vAlpha);
  }
`;

export function Starfield({
  count,
  holeRef,
}: {
  count: number;
  holeRef: React.MutableRefObject<THREE.Vector3>;
}) {
  const material = useRef<THREE.ShaderMaterial>(null);

  const geometry = useMemo(() => {
    const positions = new Float32Array(count * 3);
    const sizes = new Float32Array(count);
    const phases = new Float32Array(count);
    const tints = new Float32Array(count);

    for (let i = 0; i < count; i++) {
      // Three shells. The near shell is sparse and large, so parallax has
      // something to bite on without the field looking gritty.
      const shell = i / count;
      const depth = shell < 0.62 ? -46 - Math.random() * 30 : shell < 0.9 ? -26 - Math.random() * 16 : -12 - Math.random() * 8;
      const spread = Math.abs(depth) * 0.95;

      positions[i * 3] = (Math.random() - 0.5) * spread * 2.1;
      positions[i * 3 + 1] = (Math.random() - 0.5) * spread * 1.3;
      positions[i * 3 + 2] = depth;

      sizes[i] = shell < 0.62 ? 0.45 + Math.random() * 0.6 : 0.7 + Math.random() * 1.4;
      phases[i] = Math.random();
      tints[i] = Math.random();
    }

    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    g.setAttribute("aSize", new THREE.BufferAttribute(sizes, 1));
    g.setAttribute("aPhase", new THREE.BufferAttribute(phases, 1));
    g.setAttribute("aTint", new THREE.BufferAttribute(tints, 1));
    return g;
  }, [count]);

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uPixelRatio: { value: 1 },
      uHole: { value: new THREE.Vector3() },
    }),
    [],
  );

  useFrame((state, dt) => {
    const m = material.current;
    if (!m) return;
    m.uniforms.uTime.value += dt;
    m.uniforms.uPixelRatio.value = Math.min(state.gl.getPixelRatio(), 2);
    m.uniforms.uHole.value.copy(holeRef.current);
  });

  return (
    <points geometry={geometry} frustumCulled={false} renderOrder={-3}>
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
