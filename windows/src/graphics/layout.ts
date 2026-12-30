// Exact Mac layout geometry from WindowModel.swift & StartPlaces.

export function sidebarWidth(windowWidth: number): number {
  return Math.min(300, Math.max(260, Math.round(windowWidth * 0.245)));
}

export const StartPlaces = {
  oneLine: 104,
  gap: 14,
  bottom: 24,
  side: 24,
  top: 16,
  aboveBox: 26,
  minimumHole: 64,
  maximumHole: 260,

  calculate(room: number, boxHeight: number, wantedBelow: number) {
    const wished = Math.min(
      Math.round(room * 0.46 - this.oneLine / 2),
      room - boxHeight - this.gap - wantedBelow
    );

    const space = wished - this.aboveBox - 8;
    const hole = space < this.minimumHole ? 0 : Math.min(space, this.maximumHole);
    const box = Math.max(wished, this.top);
    const below = Math.max(0, Math.min(wantedBelow, room - box - boxHeight - this.gap));

    return {
      hole,
      box,
      below,
      holeTop: box - this.aboveBox - hole,
      movedBox(progress: number): number {
        return box + (Math.max(box, room - 24 - boxHeight) - box) * progress;
      },
    };
  },
};
