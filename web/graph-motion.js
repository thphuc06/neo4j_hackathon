const HOPS = [
  { pull: .52, damping: 58 },
  { pull: .26, damping: 92 },
  { pull: .11, damping: 132 },
];
const GAP = 4;
const DIRECTIONS = Array.from({ length: 12 }, (_, index) => {
  const angle = index * Math.PI / 6;
  return [Math.cos(angle), Math.sin(angle)];
});

function overlaps(a, b) {
  return Math.abs(a.x - b.x) < (a.width + b.width) / 2 + GAP
    && Math.abs(a.y - b.y) < (a.height + b.height) / 2 + GAP;
}

function vacancy(box, occupied, start) {
  const fits = candidate => !occupied.some(other => overlaps(candidate, other));
  if (fits(box)) return box;
  const candidates = [];
  for (const other of occupied) {
    if (!overlaps(box, other)) continue;
    const dx = (box.width + other.width) / 2 + GAP + .1;
    const dy = (box.height + other.height) / 2 + GAP + .1;
    candidates.push({ ...box, x: other.x - dx }, { ...box, x: other.x + dx },
      { ...box, y: other.y - dy }, { ...box, y: other.y + dy });
  }
  candidates.sort((a, b) => Math.hypot(a.x - box.x, a.y - box.y) - Math.hypot(b.x - box.x, b.y - box.y));
  const next = candidates.find(fits);
  if (next) return next;
  for (let radius = 12; radius <= 144; radius += 12) {
    for (const [dx, dy] of DIRECTIONS) {
      const candidate = { ...box, x: box.x + dx * radius, y: box.y + dy * radius };
      if (fits(candidate)) return candidate;
    }
  }
  if (fits(start)) return start;
  const bottom = Math.max(box.y, ...occupied.map(other => other.y + other.height / 2));
  return { ...box, y: bottom + box.height / 2 + GAP + .1 };
}

export function startGraphMotion(key, positions, edges) {
  const neighbors = new Map();
  for (const { a, b } of edges) {
    if (!neighbors.has(a)) neighbors.set(a, new Set());
    if (!neighbors.has(b)) neighbors.set(b, new Set());
    neighbors.get(a).add(b);
    neighbors.get(b).add(a);
  }
  const points = new Map([[key, { ...positions.get(key), pull: 1, damping: 40 }]]);
  let frontier = [key];
  for (const behavior of HOPS) {
    const next = [];
    for (const id of frontier) for (const other of neighbors.get(id) ?? []) {
      if (points.has(other)) continue;
      points.set(other, { ...positions.get(other), ...behavior });
      next.push(other);
    }
    frontier = next;
  }
  const fixed = [...positions].filter(([id]) => !points.has(id)).map(([, point]) => point);
  return { key, points, fixed, targets: new Map(), x: 0, y: 0, released: false };
}

export function placeGraphTargets(motion) {
  const occupied = [...motion.fixed];
  for (const [id, origin] of motion.points) {
    const pinned = id === motion.key && !motion.released;
    const pull = origin.pull * (motion.released && id !== motion.key ? .48 : 1);
    const target = { ...origin, x: origin.x + motion.x * pull, y: origin.y + motion.y * pull };
    const destination = pinned ? target : vacancy(target, occupied, origin);
    motion.targets.set(id, destination);
    occupied.push(destination);
  }
}
