// Inputs are 64 x 36 RGB thumbnails in presentation order.
const WIDTH = 64;
const PIXELS = WIDTH * 36;

function features({ time, thumbnail }) {
  const [h, m, s] = time.split(':').map(Number);
  const histogram = new Uint16Array(64);
  let edges = 0;
  for (let i = 0; i < PIXELS; i++) {
    const k = i * 3;
    histogram[((thumbnail[k] >> 6) << 4) | ((thumbnail[k+1] >> 6) << 2) | (thumbnail[k+2] >> 6)]++;
    if (i % WIDTH) edges += Math.abs(thumbnail[k+1] - thumbnail[k-2]);
    if (i >= WIDTH) edges += Math.abs(thumbnail[k+1] - thumbnail[k+1-WIDTH*3]);
  }
  return { t: h*3600 + m*60 + s, thumbnail, histogram, sharp: Math.min(1, edges/(PIXELS*32)) };
}

function difference(a, b) {
  let colors = 0, sum = 0, peak = 0;
  const tiles = new Uint32Array(8*6);
  for (let i = 0; i < 64; i++) colors += Math.abs(a.histogram[i] - b.histogram[i]);
  for (let i = 0; i < PIXELS; i++) {
    const k = 3*i;
    const value = Math.abs(a.thumbnail[k]-b.thumbnail[k]) +
      Math.abs(a.thumbnail[k+1]-b.thumbnail[k+1]) + Math.abs(a.thumbnail[k+2]-b.thumbnail[k+2]);
    sum += value;
    const tile = Math.floor(i/(WIDTH*6))*8 + ((i%WIDTH) >> 3);
    tiles[tile] += value;
    peak = Math.max(peak, tiles[tile]);
  }
  const mean = sum/(PIXELS*765);
  return { mean, peak: peak/(48*765), score: 0.55*mean + 0.45*colors/(2*PIXELS) };
}

// Compare a change with the typical change in this part of the video.
// Exclude the two edges of the candidate itself from its baseline.
function nearbyMedian(f, delta, i, interval) {
  const scores = [];
  const radius = 2 * interval;
  for (let j = Math.max(1,i-12); j <= Math.min(f.length-1,i+12); j++) {
    if (j !== i && j !== i+1 && Math.abs(f[j].t-f[i].t) <= radius) scores.push(delta[j].score);
  }
  if (scores.length < 3) return 0.20;
  scores.sort((a,b) => a-b);
  return scores[Math.floor(scores.length/2)];
}

export function groupEvents(frames, interval, mode = 'auto') {
  if (frames.length < 3 || mode === false) return frames;
  const f = frames.map(features);
  // A candidate can only be omitted if both neighboring observations
  // fit within the requested coverage interval. No file-wide density gate.
  const maxSpan = interval + 0.05;
  if (mode === 'auto' && (f.at(-1).t < 60 ||
      !f.some((x,i) => i > 0 && i+1 < f.length && f[i+1].t-f[i-1].t <= maxSpan))) return frames;
  const selected = new Map([[0,'opening'], [frames.length-1,'ending']]);
  const delta = f.map((x,i) => difference(x, f[Math.max(0,i-1)]));
  const weights = f.map((x,i) => {
    if (frames[i].repeatedAt?.length) selected.set(i,'recurring_image');
    if (!i || i === f.length-1) return 0;
    const before = delta[i], after = delta[i+1];
    const across = difference(f[i-1], f[i+1]);
    const peak = Math.min(before.peak, after.peak);
    const novelty = Math.min(before.score, after.score);
    const typical = nearbyMedian(f,delta,i,interval);
    const threshold = Math.min(0.36, Math.max(0.12, typical*1.65));
    // An A-B-A excursion is easily lost to simple time sampling. Check
    // localized excursions too, e.g. a small insert over a static backdrop.
    if (across.mean < 0.025 && across.peak < peak*0.45 && peak > 0.13)
      selected.set(i,'brief_local_change');
    else if (novelty > 0.36 && across.score < novelty*0.65)
      selected.set(i,'brief_insert');
    else if (before.score > 0.52 && after.score < before.score*0.55)
      selected.set(i,'strong_transition');
    else if (mode === 'auto' && (novelty > threshold ||
        (before.score > Math.min(0.48, threshold*1.4) && after.score < before.score*0.55)))
      selected.set(i,'local_event');
    else if (mode === 'auto' && !selected.has(i) && f[i+1].t-f[i-1].t > maxSpan)
      selected.set(i,'sparse_coverage');
    return Math.min(0.88, before.score*0.95 + novelty*0.45 + x.sharp*0.19 + before.peak*0.1);
  });
  // A transition can be a blur or an obstruction. Keep the event itself
  // and protect the clearer of its immediate neighbors when close in time.
  for (const [i,reason] of [...selected]) {
    if (!['brief_insert','strong_transition','local_event'].includes(reason) || f[i].sharp >= 0.20) continue;
    const neighbors = [i-1,i+1].filter(j => Math.abs(f[j].t - f[i].t) <= 0.5);
    const best = neighbors.sort((a,b) => f[b].sharp-f[a].sharp)[0];
    if (best !== undefined && !selected.has(best) && f[best].sharp > f[i].sharp + 0.14) {
      selected.set(best, 'clear_neighbor');
    }
  }
  // Find a low-cost path between protected events. A clear novel frame
  // costs less to include. Do not bridge a gap longer than one interval
  // unless the source itself has no candidate in that interval.
  const cost = [0], parent = [0];
  let anchor = 0;
  for (let i=1; i<f.length; i++) {
    let best = Infinity;
    for (let j=i-1; j>=anchor; j--) {
      const gap = f[i].t - f[j].t;
      if (gap > maxSpan && j !== i-1) break;
      const value = cost[j] + 1 - weights[i] + 0.2 * Math.max(0, 1-gap/interval)**2;
      if (value < best) { best = value; parent[i] = j; }
    }
    cost[i] = best;
    if (selected.has(i)) anchor = i;
  }
  for (let i=f.length-1; i>0; i=parent[i]) {
    if (!selected.has(i)) selected.set(i,'group_representative');
  }
  // An insert can span several similar images (A-B-B-C). Neither B is
  // unusual relative to both immediate neighbors. Compare the entire skipped
  // span to the retained views bracketing it and restore its clearest outlier.
  if (mode === 'auto') {
    const kept = [...selected.keys()].sort((a,b) => a-b);
    for (let k=1; k<kept.length; k++) {
      const left = kept[k-1], right = kept[k];
      let best, bestScore = 0;
      for (let i=left+1; i<right; i++) {
        if (f[i].t < 60 && f[i].t-f[i-1].t > 1 && f[i+1].t-f[i].t > 1) {
          selected.set(i,'opening_detail');
          continue;
        }
        const a = difference(f[left],f[i]);
        const b = difference(f[right],f[i]);
        const contrast = Math.min(a.score,b.score);
        const hasSimilarNeighbor = (i>left+1 && delta[i].score < contrast*0.35) ||
          (i<right-1 && delta[i+1].score < contrast*0.35);
        const threshold = hasSimilarNeighbor ? 0.14 :
          Math.min(0.30, Math.max(0.14, nearbyMedian(f,delta,i,interval)*1.2));
        const score = contrast + 0.12*f[i].sharp;
        if (contrast >= threshold && score > bestScore) {
          best = i;
          bestScore = score;
        }
      }
      if (best !== undefined) selected.set(best,'distinct_insert');
    }
  }
  return frames.flatMap((frame,i) => selected.has(i) ? [{...frame, reason: selected.get(i)}] : []);
}
