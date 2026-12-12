"use strict";

// Figure gallery, high-resolution viewer and keyboard controls.
const figureViewer = document.getElementById("figureViewer");
let viewerFigures = [], figureIndex = 0;

const figureStage = document.getElementById("figureStage");
const zoomSteps = [1, 1.5, 2, 3, 4];
let zoomIndex = 0;

function setFigureZoom(index) {
  const image = document.getElementById("focusedFigure");
  const before = image.getBoundingClientRect();
  const stage = figureStage.getBoundingClientRect();
  const pointX = before.width ? (stage.left + figureStage.clientWidth / 2 - before.left) / before.width : 0.5;
  const pointY = before.height ? (stage.top + figureStage.clientHeight / 2 - before.top) / before.height : 0.5;
  if (zoomIndex === 0 && before.width) figureStage.style.setProperty("--fit-width", before.width + "px");
  zoomIndex = Math.max(0, Math.min(index, zoomSteps.length - 1));
  const zoom = zoomSteps[zoomIndex];
  figureViewer.classList.toggle("zoomed", zoom > 1);
  figureStage.style.setProperty("--zoom", zoom);
  const after = image.getBoundingClientRect();
  const expanded = figureStage.getBoundingClientRect();
  figureStage.scrollLeft += after.left + pointX * after.width - expanded.left - figureStage.clientWidth / 2;
  figureStage.scrollTop += after.top + pointY * after.height - expanded.top - figureStage.clientHeight / 2;
  document.getElementById("figureZoom").textContent = zoom * 100 + "%";
  document.getElementById("zoomOutFigure").disabled = zoomIndex === 0;
  document.getElementById("zoomInFigure").disabled = zoomIndex === zoomSteps.length - 1;
}
document.getElementById("zoomInFigure").onclick = () => setFigureZoom(zoomIndex + 1);
document.getElementById("zoomOutFigure").onclick = () => setFigureZoom(zoomIndex - 1);

function focusFigure(index) {
  if (index < 0 || index >= viewerFigures.length) return;
  figureIndex = index;
  const item = viewerFigures[index];
  const image = document.getElementById("focusedFigure");
  image.onload = () => {
    if (image.naturalHeight) figureStage.style.setProperty("--figure-ratio", image.naturalWidth / image.naturalHeight);
  };
  image.alt = "Figure " + (index + 1);
  setFigureZoom(0);
  image.src = item.url;
  // Keep the thumbnail visible while the original PDF crop renders.
  if (item.detail_url) {
    const detail = new Image();
    detail.onload = () => {
      if (viewerFigures[figureIndex] === item) image.src = item.detail_url;
    };
    detail.onerror = () => {
      if (viewerFigures[figureIndex] === item && item.raster_url) image.src = item.raster_url;
    };
    detail.src = item.detail_url;
  }
  const caption = document.getElementById("figureCaption");
  caption.textContent = item.caption || "No caption available.";
  caption.scrollTop = 0;
  document.getElementById("figurePosition").textContent =
    "Figure " + (index + 1) + " of " + viewerFigures.length;
  document.getElementById("prevFigure").disabled = index === 0;
  document.getElementById("nextFigure").disabled = index === viewerFigures.length - 1;
}

function renderFigureGallery(panel, items) {
  panel.innerHTML = '<h4>Figures</h4><div class="figureGrid"></div>';
  const grid = panel.lastElementChild;
  items.forEach((item, index) => {
    const tile = document.createElement("button");
    tile.setAttribute("aria-label", "Open figure " + (index + 1));
    const img = document.createElement("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = "";
    img.src = item.url;
    tile.append(img);
    tile.onclick = () => {
      viewerFigures = items;
      focusFigure(index);
      figureViewer.showModal();
    };
    grid.append(tile);
  });
}

document.getElementById("prevFigure").onclick = () => focusFigure(figureIndex - 1);
document.getElementById("nextFigure").onclick = () => focusFigure(figureIndex + 1);
document.getElementById("closeViewer").onclick = () => figureViewer.close();
figureViewer.addEventListener("keydown", ev => {
  if (!ev.ctrlKey && !ev.metaKey && ["+", "=", "-", "0"].includes(ev.key)) {
    ev.preventDefault();
    setFigureZoom(ev.key === "0" ? 0 : zoomIndex + (ev.key === "-" ? -1 : 1));
  }
  if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
    ev.preventDefault();
    focusFigure(figureIndex + (ev.key === "ArrowLeft" ? -1 : 1));
  }
});
figureViewer.addEventListener("close", () => { viewerFigures = []; });
