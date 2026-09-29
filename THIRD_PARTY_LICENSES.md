# Third-Party Licenses & Intellectual Property Governance
## DealFinder Virtual Try-On (VTON) Subsystem

This document provides an exhaustive, authoritative audit of all software components, neural model weights, and datasets utilized by or integrated into DealFinder's Virtual Try-On module.

---

## 1. Summary of Licensing Classifications

| Component | Upstream Repository / Author | Code License | Model Weights License | Commercial SaaS / Affiliate Use | Status for DealFinder |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FASHN VTON v1.5 (Main)** | `fashn-AI/fashn-vton-1.5` | Apache 2.0 | Apache 2.0 | **Permitted** | **Approved (Category A)** |
| **MediaPipe Pose** | Google LLC (`@mediapipe/pose`) | Apache 2.0 | Apache 2.0 | **Permitted** | **Approved (Category A)** |
| **BiRefNet (Garment Isolator)**| `ZhengPeng7/BiRefNet` | MIT | MIT | **Permitted** | **Approved (Category A)** |
| **DWPose (Body Keypoints)** | IDEA-Research (`DWPose`) | Apache 2.0 | Apache 2.0 | **Permitted** | **Approved (Category A)** |
| **SCHP (Human Parser)** | Peike Li (`Self-Correction-Human-Parsing`)| MIT | MIT | **Permitted** | **Approved (Category A)** |
| **NVIDIA SegFormer** | NVIDIA Corporation | Apache 2.0 | NVIDIA SegFormer License (Academic/NC) | **Restricted without commercial license** | **Gated / Segregated** |
| **VITON-HD / DressCode Datasets** | Academic Consortia | N/A | CC-BY-NC 4.0 | **Strictly Prohibited** | **Excluded from Stack** |
| **IDM-VTON / CatVTON / OOTDiffusion** | Academic Research Teams | Varied | CC-BY-NC-SA 4.0 | **Strictly Prohibited** | **Excluded from Stack** |

---

## 2. Component-by-Component Legal Analysis

### 2.1 FASHN VTON v1.5 (Core Diffusion Inpainting)
* **Author**: FASHN AI ([https://github.com/fashn-AI/fashn-vton-1.5](https://github.com/fashn-AI/fashn-vton-1.5))
* **Weights**: Hugging Face ([https://huggingface.co/fashn-ai/fashn-vton-1.5](https://huggingface.co/fashn-ai/fashn-vton-1.5))
* **License**: **Apache License, Version 2.0**
* **Verification**: Verified via top-level `LICENSE` in GitHub and `license: apache-2.0` in the Hugging Face model card metadata.
* **Commercial Rights**:
  - Commercial exploitation: Yes.
  - Sublicensing and redistribution: Yes (with notice).
  - Modification and patent grant: Included under Section 3 of Apache 2.0.
* **DealFinder Integration**: Used as the primary self-hostable neural try-on worker in `local_gpu` or `remote_worker` mode.

### 2.2 Google MediaPipe Pose (Live AR Engine)
* **Author**: Google LLC ([https://github.com/google/mediapipe](https://github.com/google/mediapipe))
* **License**: **Apache License, Version 2.0**
* **Execution**: Runs 100% client-side inside the user's browser via WebAssembly (WASM).
* **Commercial Rights**: Full commercial rights. No camera frames or video streams are ever transmitted to or stored on DealFinder servers during Live Mirror operations.

### 2.3 BiRefNet (Garment Background Extraction)
* **Author**: ZhengPeng7 ([https://github.com/ZhengPeng7/BiRefNet](https://github.com/ZhengPeng7/BiRefNet))
* **Weights**: Hugging Face `ZhengPeng7/BiRefNet`
* **License**: **MIT License**
* **Commercial Rights**: Full commercial freedom subject to standard copyright attribution notice.

### 2.4 DWPose (Whole-Body Pose Estimation)
* **Author**: IDEA-Research ([https://github.com/IDEA-Research/DWPose](https://github.com/IDEA-Research/DWPose))
* **License**: **Apache License, Version 2.0**
* **Commercial Rights**: Fully cleared for commercial inference pipelines.

### 2.5 SCHP (Self-Correction Human Parsing)
* **Author**: Peike Li ([https://github.com/PeikeLi/Self-Correction-Human-Parsing](https://github.com/PeikeLi/Self-Correction-Human-Parsing))
* **License**: **MIT License**
* **Commercial Rights**: MIT permissive. Cleared for commercial body segmentation.

---

## 3. Critical Licensing Gate: NVIDIA SegFormer & Human Parser Notice

The default `fashn-human-parser` published by FASHN AI is derived from NVIDIA's SegFormer architecture:
* **Code**: Apache-2.0
* **Base Pretrained Weights (`nvidia/segformer-b0-finetuned-...`)**: Subject to the **NVIDIA SegFormer License Agreement**, which restricts commercial redistribution and production commercial use unless explicit enterprise permission is obtained from NVIDIA.

### DealFinder Governance Policy:
1. **Tier 1 (Live Mirror)**: Uses **MediaPipe Pose** (Apache 2.0) and client-side WebGL canvas manipulation. **Zero SegFormer code or weights are touched.** 100% commercially cleared.
2. **Tier 2 (FASHN VTON Maskless Mode)**: FASHN VTON v1.5 operates directly in **pixel space without mandatory segmentation masks**. In standard maskless mode, the pipeline bypasses human parsing entirely, maintaining full Apache 2.0 compliance.
3. **Tier 3 (Fitted Parsing Mode)**: If human parsing is enabled, DealFinder defaults to **SCHP (MIT License)** or requires the administrator to configure an explicit commercial clearance token before loading NVIDIA SegFormer checkpoints.
4. **Development Flag**: `TRYON_MODE=browser_only` is the default deployment posture. HD GPU generation is gated behind an explicit admin environment flag (`TRYON_MODE=local_gpu` or `remote_worker`).

---

## 4. E-Commerce Image & Privacy Compliance

1. **Retailer Images (Myntra, AJIO, Amazon, Flipkart, Meesho)**:
   - Scraped product images are used strictly as transient garment reference conditions.
   - DealFinder does not resell, store permanently, or create a derivative public image database of retailer catalog photography.
   - All extracted garment cutouts are stored in an ephemeral, memory-capped cache with time-to-live expiration.
2. **User Biometric Data Protection (DPDPA 2023 / GDPR)**:
   - Camera video frames in Live Mirror mode **never leave the user's browser**.
   - User photos uploaded for HD Try-On are stored in volatile scratch storage (`backend/scratch/tryon`) and automatically pruned after 15 minutes by `TemporaryStorageManager`.
