export function setupPointerGlow(
  elements,
  {
    matchMedia = (query) => window.matchMedia(query),
    requestFrame = (callback) => window.requestAnimationFrame(callback),
    cancelFrame = (frame) => window.cancelAnimationFrame(frame),
  } = {},
) {
  if (
    matchMedia('(prefers-reduced-motion: reduce)').matches ||
    !matchMedia('(pointer: fine)').matches
  ) {
    return () => {};
  }

  const cleanups = Array.from(elements, (element) => {
    let frame = 0;
    let pointer = null;

    const update = () => {
      frame = 0;
      if (!pointer) return;
      const bounds = element.getBoundingClientRect();
      element.style.setProperty('--pointer-x', `${pointer.x - bounds.left}px`);
      element.style.setProperty('--pointer-y', `${pointer.y - bounds.top}px`);
    };

    const onPointerMove = (event) => {
      if (event.pointerType === 'touch') return;
      pointer = { x: event.clientX, y: event.clientY };
      if (!frame) frame = requestFrame(update);
    };

    const onPointerLeave = () => {
      pointer = null;
      if (frame) cancelFrame(frame);
      frame = 0;
      element.style.removeProperty('--pointer-x');
      element.style.removeProperty('--pointer-y');
    };

    element.addEventListener('pointermove', onPointerMove, { passive: true });
    element.addEventListener('pointerleave', onPointerLeave, { passive: true });

    return () => {
      onPointerLeave();
      element.removeEventListener('pointermove', onPointerMove);
      element.removeEventListener('pointerleave', onPointerLeave);
    };
  });

  return () => cleanups.forEach((cleanup) => cleanup());
}
