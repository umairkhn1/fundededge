// Wireframe knot + drifting particles behind the hero. Three.js from CDN.
import * as THREE from 'https://unpkg.com/three@0.160.0/build/three.module.js';

const canvas = document.getElementById('hero3d');
if (canvas) {
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(50, 1, 0.1, 100);
  camera.position.set(0, 0, 7);

  const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));

  const knot = new THREE.Mesh(
    new THREE.TorusKnotGeometry(1.7, 0.42, 180, 24),
    new THREE.MeshBasicMaterial({ color: 0x0781fe, wireframe: true, transparent: true, opacity: 0.22 })
  );
  scene.add(knot);

  const count = 420;
  const positions = new Float32Array(count * 3);
  for (let i = 0; i < count * 3; i++) positions[i] = (Math.random() - 0.5) * 16;
  const dots = new THREE.Points(
    positions.length ? new THREE.BufferGeometry().setAttribute('position', new THREE.BufferAttribute(positions, 3)) : null,
    new THREE.PointsMaterial({ color: 0x3daafe, size: 0.045, transparent: true, opacity: 0.55 })
  );
  scene.add(dots);

  function resize() {
    const w = canvas.clientWidth || window.innerWidth;
    const h = canvas.clientHeight || 520;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  resize();
  window.addEventListener('resize', resize);

  let px = 0, py = 0;
  window.addEventListener('pointermove', (e) => {
    px = (e.clientX / window.innerWidth - 0.5) * 0.6;
    py = (e.clientY / window.innerHeight - 0.5) * 0.4;
  });

  const clock = new THREE.Clock();
  function tick() {
    const t = clock.getElapsedTime();
    knot.rotation.x = t * 0.12 + py;
    knot.rotation.y = t * 0.16 + px;
    dots.rotation.y = t * 0.03;
    renderer.render(scene, camera);
    requestAnimationFrame(tick);
  }
  tick();
}
