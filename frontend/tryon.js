/**
 * DealFinder Anywhere Try-On: Client-Side Controller & Orchestrator
 * Integrates Live Mirror AR (client-side) and HD Photorealistic VTON (server-side).
 */
(function () {
  "use strict";

  const STORAGE_KEYS = {
    GARMENT: "dealfinder_tryon_garment",
    PERSON_ID: "dealfinder_tryon_person_id",
    LAST_JOB: "dealfinder_tryon_last_job",
  };

  const AnywhereTryOn = {
    activeGarment: null,
    personId: null,
    currentJobId: null,
    pollTimer: null,
    jobStartTime: null,
    activeMode: "live", // "live" | "hd"

    init() {
      this.bindEvents();
      this.restoreSession();
      this.handleHashRouting();
      window.addEventListener("hashchange", () => this.handleHashRouting());
    },

    bindEvents() {
      // Global delegated listener for Try On buttons
      document.addEventListener("click", (e) => {
        const tryBtn = e.target.closest('button[data-action="tryon"]');
        if (tryBtn) {
          e.preventDefault();
          this.openForProduct({
            vKey: tryBtn.dataset.vkey || "",
            title: tryBtn.dataset.title || "",
            imgUrl: tryBtn.dataset.imgurl || "",
            store: tryBtn.dataset.store || "",
            price: Number(tryBtn.dataset.price) || 0,
            url: tryBtn.dataset.url || "",
          });
        }
      });

      // Delegated listener for result actions
      document.addEventListener("click", (e) => {
        if (e.target.closest("#btn-share-tryon")) {
          this.shareResult();
        } else if (e.target.closest("#btn-change-tryon-garment")) {
          this.showStep("garment");
        } else if (e.target.closest("#btn-cancel-job")) {
          this.cancelCurrentJob();
        } else if (e.target.closest("#btn-reuse-photo")) {
          this.reuseStoredPhoto();
        }
      });

      // Hook window.openTryOnModal so AnywhereTryOn state stays in sync
      const hookOpen = () => {
        if (typeof window.openTryOnModal === "function" && !window.openTryOnModal._hooked) {
          const orig = window.openTryOnModal;
          window.openTryOnModal = (...args) => {
            orig.apply(window, args);
            const [vKey, title, imgUrl, store, price] = args;
            this.activeGarment = { vKey, title, imgUrl, store, price };
            this.persistSession();
            this.updateGarmentDisplay(this.activeGarment);
          };
          window.openTryOnModal._hooked = true;
        }
      };
      hookOpen();
      setTimeout(hookOpen, 500);
    },

    openForProduct(product) {
      this.activeGarment = product;
      this.persistSession();

      // If openTryOnModal exists in global scope (from app.js), trigger standard opening
      if (typeof window.openTryOnModal === "function") {
        window.openTryOnModal(
          product.vKey,
          product.title,
          product.imgUrl,
          product.store,
          product.price
        );
      }

      // Update sidebar details and buy link
      this.updateGarmentDisplay(product);

      // Check URL hash
      window.location.hash = `#tryon`;
    },

    updateGarmentDisplay(product) {
      const storeBadge = document.getElementById("tryon-store-badge");
      const titleEl = document.getElementById("tryon-product-title");
      const priceEl = document.getElementById("tryon-product-price");
      const imgEl = document.getElementById("tryon-garment-img");
      const buyBtn = document.getElementById("btn-tryon-buy");

      if (storeBadge) storeBadge.textContent = `🏪 ${product.store || "Store"}`;
      if (titleEl) titleEl.textContent = product.title || "Selected Item";
      if (priceEl && typeof window.fmtINR === "function") priceEl.textContent = window.fmtINR(product.price || 0);
      if (imgEl && product.imgUrl) imgEl.src = product.imgUrl;
      if (buyBtn && product.url) {
        buyBtn.href = product.url;
        buyBtn.target = "_blank";
        buyBtn.rel = "noopener noreferrer";
      }
    },

    async uploadPersonPhoto(file) {
      if (!file) return;

      const formData = new FormData();
      formData.append("file", file);

      const errorBanner = document.getElementById("tryon-hd-error-banner");
      if (errorBanner) errorBanner.style.display = "none";

      try {
        const res = await fetch("/api/v1/tryon/person", {
          method: "POST",
          body: formData,
        });

        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new Error(errData.detail?.message || "Failed to upload person photo.");
        }

        const data = await res.json();
        this.personId = data.person_id;
        sessionStorage.setItem(STORAGE_KEYS.PERSON_ID, this.personId);

        // Preview uploaded photo
        const reader = new FileReader();
        reader.onload = (e) => {
          const previewImg = document.getElementById("tryon-person-preview");
          const emptyState = document.getElementById("tryon-person-empty-state");
          if (previewImg) {
            previewImg.src = e.target.result;
            previewImg.style.display = "block";
          }
          if (emptyState) emptyState.style.display = "none";
        };
        reader.readAsDataURL(file);

      } catch (err) {
        if (errorBanner) {
          errorBanner.textContent = err.message;
          errorBanner.style.display = "block";
        }
      }
    },

    async startHDGeneration() {
      if (!this.personId && !window.TryOnState?.personImageBase64) {
        alert("Please provide or capture a photo first.");
        return;
      }

      const categorySelect = document.getElementById("tryon-hd-category-select");
      const category = categorySelect ? categorySelect.value : "tops";

      const formView = document.getElementById("tryon-hd-form-view");
      const progressView = document.getElementById("tryon-hd-progress-view");
      const resultView = document.getElementById("tryon-hd-result-view");
      const titleEl = document.getElementById("tryon-progress-title");
      const descEl = document.getElementById("tryon-progress-desc");
      const barEl = document.getElementById("tryon-progress-bar");
      const pctEl = document.getElementById("tryon-progress-pct");

      if (formView) formView.style.display = "none";
      if (resultView) resultView.style.display = "none";
      if (progressView) progressView.style.display = "flex";

      this.jobStartTime = Date.now();
      const stages = [
        { pct: 20, title: "Analyzing Body Posture & Alignment...", desc: "Detecting torso and landmark keypoints." },
        { pct: 50, title: "Synthesizing Garment Texture...", desc: "Draping garment fabric in pixel space with FASHN VTON." },
        { pct: 85, title: "Blending Lighting & Folds...", desc: "Refining shadow contours, collars, and seams." },
      ];

      let stageIdx = 0;
      const stageInterval = setInterval(() => {
        if (stageIdx < stages.length) {
          const s = stages[stageIdx++];
          if (titleEl) titleEl.textContent = s.title;
          if (descEl) descEl.textContent = s.desc;
          if (barEl) barEl.style.width = `${s.pct}%`;
          if (pctEl) pctEl.textContent = `${s.pct}%`;
        }
      }, 1200);

      try {
        const payload = {
          person_id: this.personId,
          category: category,
          quality: "high",
        };

        if (this.activeGarment?.imgUrl) {
          payload.garment_image_url = this.activeGarment.imgUrl;
        } else if (window.TryOnState?.activeProduct?.imgUrl) {
          payload.garment_image_url = window.TryOnState.activeProduct.imgUrl;
        }

        // If personId not set, send raw base64
        if (!payload.person_id && window.TryOnState?.personImageBase64) {
          payload.person_image_b64 = window.TryOnState.personImageBase64;
        }

        const res = await fetch("/api/v1/tryon/jobs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });

        clearInterval(stageInterval);

        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          throw new Error(errData.detail?.message || "Failed to submit try-on job.");
        }

        const job = await res.json();
        this.currentJobId = job.id || job.job_id;
        sessionStorage.setItem(STORAGE_KEYS.LAST_JOB, this.currentJobId);
        window.location.hash = `#tryon/${this.currentJobId}`;

        // Poll job status until done or timeout
        this.pollJob(this.currentJobId);

      } catch (err) {
        clearInterval(stageInterval);
        if (progressView) progressView.style.display = "none";
        if (formView) formView.style.display = "flex";
        const errorBanner = document.getElementById("tryon-hd-error-banner");
        if (errorBanner) {
          errorBanner.textContent = err.message;
          errorBanner.style.display = "block";
        }
      }
    },

    async pollJob(jobId) {
      if (this.pollTimer) clearTimeout(this.pollTimer);

      const check = async () => {
        try {
          const res = await fetch(`/api/v1/tryon/jobs/${jobId}`);
          if (!res.ok) throw new Error("Could not check job progress.");

          const job = await res.json();

          if (job.status === "done") {
            this.showResult(job);
          } else if (job.status === "failed") {
            throw new Error(job.error_message || "Generation failed at neural provider.");
          } else {
            // Update progress bar
            const barEl = document.getElementById("tryon-progress-bar");
            const pctEl = document.getElementById("tryon-progress-pct");
            const pct = Math.max(30, job.progress_pct || 40);
            if (barEl) barEl.style.width = `${pct}%`;
            if (pctEl) pctEl.textContent = `${pct}%`;

            this.pollTimer = setTimeout(check, 1000);
          }
        } catch (err) {
          const progressView = document.getElementById("tryon-hd-progress-view");
          const formView = document.getElementById("tryon-hd-form-view");
          const errorBanner = document.getElementById("tryon-hd-error-banner");
          if (progressView) progressView.style.display = "none";
          if (formView) formView.style.display = "flex";
          if (errorBanner) {
            errorBanner.textContent = err.message;
            errorBanner.style.display = "block";
          }
        }
      };

      this.pollTimer = setTimeout(check, 800);
    },

    showResult(job) {
      const progressView = document.getElementById("tryon-hd-progress-view");
      const resultView = document.getElementById("tryon-hd-result-view");
      const beforeImg = document.getElementById("tryon-comp-before-img");
      const afterImg = document.getElementById("tryon-comp-after-img");
      const timeBadge = document.getElementById("tryon-render-time-badge");
      const downloadBtn = document.getElementById("btn-download-tryon");

      if (progressView) progressView.style.display = "none";
      if (resultView) resultView.style.display = "flex";

      const resultUrl = job.result_url || `/api/v1/tryon/result/${job.id || job.job_id}.jpg`;

      // Set before image (person photo or preview)
      const personPreview = document.getElementById("tryon-person-preview");
      if (beforeImg && personPreview && personPreview.src) {
        beforeImg.src = personPreview.src;
      }

      if (afterImg) afterImg.src = resultUrl;
      if (downloadBtn) {
        downloadBtn.href = resultUrl;
        downloadBtn.download = `dealfinder_tryon_${job.id || "fit"}.jpg`;
      }

      const tryonBuyBtn = document.getElementById("btn-tryon-buy");
      if (tryonBuyBtn && this.activeGarment && this.activeGarment.url) {
        tryonBuyBtn.href = this.activeGarment.url;
        tryonBuyBtn.target = "_blank";
        tryonBuyBtn.rel = "noopener noreferrer";
      }

      if (timeBadge) {
        const elapsed = this.jobStartTime ? ((Date.now() - this.jobStartTime) / 1000).toFixed(1) : "3.5";
        timeBadge.textContent = `Generated in ${elapsed}s (FASHN VTON v1.5)`;
      }

      if (typeof window.updateComparisonSlider === "function") {
        window.updateComparisonSlider(50);
      }
    },

    reuseStoredPhoto() {
      const savedPersonId = sessionStorage.getItem(STORAGE_KEYS.PERSON_ID);
      if (savedPersonId) {
        this.personId = savedPersonId;
        const emptyState = document.getElementById("tryon-person-empty-state");
        const previewImg = document.getElementById("tryon-person-preview");
        if (emptyState) emptyState.style.display = "none";
        if (previewImg) {
          previewImg.style.display = "block";
          previewImg.src = "data:image/svg+xml;charset=utf-8,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='120' viewBox='0 0 24 24' fill='none' stroke='%236366f1' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2'%3E%3C/path%3E%3Ccircle cx='12' cy='7' r='4'%3E%3C/circle%3E%3C/svg%3E";
          previewImg.alt = "Reusing saved photo session";
        }
      }
    },

    async shareResult() {
      const afterImg = document.getElementById("tryon-comp-after-img");
      const shareUrl = window.location.href;
      const title = this.activeGarment?.title ? `Check out my Virtual Try-On for ${this.activeGarment.title} on DealFinder!` : "My DealFinder Virtual Try-On";

      if (navigator.share) {
        try {
          await navigator.share({
            title: title,
            text: "Virtually tried on using DealFinder Anywhere Try-On:",
            url: shareUrl,
          });
          return;
        } catch (e) {
          // User cancelled or share failed, fallback below
        }
      }

      // Clipboard fallback
      if (navigator.clipboard) {
        await navigator.clipboard.writeText(shareUrl);
        alert("Link copied to clipboard! You can share it anywhere.");
      } else {
        alert(`Share this link: ${shareUrl}`);
      }
    },

    cancelCurrentJob() {
      if (this.currentJobId) {
        fetch(`/api/v1/tryon/jobs/${this.currentJobId}/cancel`, { method: "POST" });
        if (this.pollTimer) clearTimeout(this.pollTimer);
        const progressView = document.getElementById("tryon-hd-progress-view");
        const formView = document.getElementById("tryon-hd-form-view");
        if (progressView) progressView.style.display = "none";
        if (formView) formView.style.display = "flex";
      }
    },

    persistSession() {
      if (this.activeGarment) {
        sessionStorage.setItem(STORAGE_KEYS.GARMENT, JSON.stringify(this.activeGarment));
      }
    },

    restoreSession() {
      try {
        const savedGarment = sessionStorage.getItem(STORAGE_KEYS.GARMENT);
        if (savedGarment) {
          this.activeGarment = JSON.parse(savedGarment);
          this.updateGarmentDisplay(this.activeGarment);
        }
        const savedPersonId = sessionStorage.getItem(STORAGE_KEYS.PERSON_ID);
        if (savedPersonId) {
          this.personId = savedPersonId;
          const reuseBtn = document.getElementById("btn-reuse-photo");
          if (reuseBtn) reuseBtn.style.display = "inline-block";
        }
      } catch (e) {
        // Ignore parse error
      }
    },

    handleHashRouting() {
      const hash = window.location.hash || "";
      if (hash.startsWith("#tryon")) {
        const modal = document.getElementById("modal-tryon");
        if (modal) {
          modal.classList.add("active");
          modal.style.display = "flex";
        }
        const parts = hash.split("/");
        if (parts.length >= 2 && parts[1]) {
          const jobId = parts[1];
          this.currentJobId = jobId;
          this.pollJob(jobId);
        }
      }
    },
  };

  // Wire into window object
  window.AnywhereTryOn = AnywhereTryOn;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => AnywhereTryOn.init());
  } else {
    AnywhereTryOn.init();
  }
})();
