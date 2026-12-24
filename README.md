# Masgent Pro

[Open the web app](https://masgent-pro-sam.onrender.com/) · [Watch the 40-second tutorial](docs/web/Masgent-tour.mp4) · [Deployment guide](web/README.md)

Build a crystal, prepare a calculation and inspect the output in one workspace. Sign in with your workspace password. **System status** shows which tools the current host can run. The screenshots and captioned tutorial show the hosted aluminium example. Viewer controls and tool counts can vary by deployment.

![Masgent dashboard with tool availability and recent runs](docs/web/dashboard.jpg)

## First calculation · a 32-site aluminium supercell

This example uses a bundled structure and runs on the web server without VASP, a cluster account or an AI key.

1. Open **Build structure → Supercell**. Choose **2×2×2 supercell of fcc Al**. The starting cell contains four atoms.
2. Check that all three repeat factors are 2. Give the run a label and select **Run tool**.
3. Open **Results library** and select the run. **Log** shows progress and any errors. Wait for **Succeeded**.
4. Under **Results**, rotate the crystal and check **Sites**. Eight copies of the four-site cell give 32 sites. The example cell edge doubles from 4.039 Å to 8.078 Å.
5. Open **Files** and download `supercell/POSCAR` to reuse the structure. **Download ZIP** saves the run archive.

| Configure the repeat | Verify the output |
|---|---|
| ![Supercell preset and repeat factors](docs/web/supercell.jpg) | ![Aluminium structure with 32 sites](docs/web/sites.jpg) |

<details><summary>Follow the run and find the output file</summary>

![Running job in the results library](docs/web/library.jpg)
![Completed aluminium run](docs/web/result.jpg)
![POSCAR in the Files tab](docs/web/files.jpg)

</details>

## Choose a workflow

| Goal | Where to start | What to check |
|---|---|---|
| Find or import a crystal | Materials explorer | Filter by element or formula. Inspect the cell and composition before using a structure. |
| Change a structure | Defects & alloys or Surfaces & interfaces | Select a host for a defect or separate crystals for an interface. Check the resulting sites and orientation. |
| Prepare a calculation | VASP inputs or DFT workflows | Review the generated files. A generated input set still needs a calculation engine. |
| Estimate energy or forces | ML potentials | Choose an installed model and task. Check the energy units and convergence. |
| Explore alloy data | ML toolkit | Inspect correlations before fitting a model. Evaluate predictions against held-out data. |
| Launch AIMD on a cluster | DFT workflows → AIMD | Connect with your institutional account, review the job and submit. Track its Slurm status in Job queue. |
| Set up NEB on a cluster | DFT workflows → NEB | Upload initial and final structures with matching cells and atom order. Review the endpoints before submission. |
| Get help | AI assistant | Review each proposed plan before approval. Local guidance can explain tools when provider credits run out. |

![Materials explorer with element filters and source tabs](docs/web/explorer.jpg)

### DOS and band structure

The integrated workflow uses the 3Dmol.js structure viewer and the DOS and band pipeline from [Friendly-UI](https://github.com/Sam-Guessoum/Masgent-Pro-Sam/commit/9d854cb2af56580bf9be16d139b05015824614b2).

1. In **DFT workflows**, choose **DOS & band structure → generate**, select a crystal and review the settings. Run the generator to prepare the workflow.
2. On a configured host, choose **Run on local VASP** from the generated run. This uses the server's Docker engine and licensed VASP image. Otherwise download the workflow, review its settings and run `RUN_ME.sh` on a configured cluster.
3. For external results, upload the complete finished workflow ZIP to **DOS & band structure → analyze**. Keep the calculation subfolders intact.
4. Inspect the graphs below the tool or reopen the run in **Results library → Analysis**. Check the energy reference, band gap and transition. Transport plots require BoltzTraP2 results. The analysis panel requires `band_gap.json`.

### Reading a reference graph

Open **DFT workflows → AIMD → Examples**. In the diffusion plot, the horizontal axis increases with inverse temperature. Points farther right therefore represent lower temperatures. Use the fitted trend to inspect the temperature dependence of diffusion. This published example is independent of the aluminium run above.

![AIMD reference plot of diffusion against inverse temperature](docs/web/graph.jpg)

## Run the web app locally

The React client calls the Flask API. The server runs tools from this checkout and stores outputs in the workspace. For a local Docker build, start in the repository root with Docker and OpenSSL installed.

```bash
docker build -f web/Dockerfile -t masgent-web .
export MASGENT_WEB_PASSWORD="$(openssl rand -hex 16)"
export MASGENT_WEB_SESSION_KEY="$(openssl rand -hex 32)"
docker run --rm -p 127.0.0.1:8080:8080 -v masgent-data:/data \
  -e MASGENT_WEB_PASSWORD -e MASGENT_WEB_SESSION_KEY \
  -e MASGENT_WEB_LOCAL_HTTP=1 masgent-web
```

Open [localhost:8080](http://localhost:8080) and use the generated password from your shell. Keep the secrets private. Use HTTPS on a shared host and omit `MASGENT_WEB_LOCAL_HTTP`. Everyone with the workspace password shares the run history. See [web configuration](web/README.md) for storage and cluster access.

**Availability.** The web container alone does not provide a licensed VASP installation. Local DOS execution needs a configured Docker host and `MASGENT_VASP_IMAGE` (default `masgent-vasp-py:6.2.1`). Cluster submission requires network access and a verified host key. SQS requires icet. If a tool is unavailable, open its example or check System status.

<!-- [![DOI](https://zenodo.org/badge/1091168992.svg)](https://doi.org/10.5281/zenodo.19456831) -->
[![DOI](https://img.shields.io/badge/DOI-10.1039/D6DD00043F-blue)](https://doi.org/10.1039/D6DD00043F)
[![DOI](https://img.shields.io/badge/DOI-10.48550/arXiv.2512.23010-blue)](https://doi.org/10.48550/arXiv.2512.23010)
[![DOI](https://img.shields.io/badge/DOI-10.5281/zenodo.19456831-blue)](https://doi.org/10.5281/zenodo.19456831)
## 🚀 Overview
Masgent is a materials simulation AI agent that streamlines **DFT workflows and analysis**, **fast machine-learning-potential (MLP) simulations**, and **lightweight ML modeling** for materials science. With automated tools for structure handling, VASP input generation, workflow preparation & analysis, and rapid property prediction, Masgent simplifies complex simulation tasks and boosts productivity for both researchers and students.


## ⭐️ Why Masgent?
Most materials-simulation tools—pymatgen, ASE, VASPkit, etc.—require manual scripting, multi-step workflows, and deep HPC expertise to run full DFT or ML-based simulations.
Masgent removes that barrier by providing a unified, AI-driven interface for structure generation, workflow preparation, fast simulations, and analysis.

**Masgent offers:**
- An AI-native simulation assistant that prepares VASP workflows, analyzes results, and answers technical questions through natural language.
- Turn-key VASP workflow templates (Convergence Test, EOS, Elastic, AIMD, NEB) with built-in analysis tools.
- Automatic generation of all VASP inputs — INCAR, KPOINTS, POTCAR, POSCAR, and HPC job scripts — with sensible defaults.
- One-command structure operations, including defect creation, supercells, slabs, interfaces, and SQS generation.
- Visualization of structures through interactive web-based viewers.
- Fast machine-learning-potential simulations using SevenNet, CHGNet, Orb-v3, and MatSim for rapid EOS, elasticity, and MD.
- Lightweight ML utilities for feature preparation, dimensionality reduction, data augmentation, hyperparameter tuning, and model training.

## 🤖 Supported AI Models
| Provider     | Model             | API Key Required | Notes                                                   |
|:-------------|:------------------|:-----------------|:--------------------------------------------------------|
| Masgent      | Masgent AI        | ❌ No            | No API key needed, response may be slower on cold start |
| OpenAI       | GPT-6 Luna        | ✅ Yes           | Requires OpenAI API key                                 |
| Anthropic    | Claude Sonnet 4.5 | ✅ Yes           | Requires Anthropic API key                              |
| Google       | Gemini 2.5 Flash  | ✅ Yes           | Requires Google API key                                 |
| xAI          | Grok 4.1 Fast     | ✅ Yes           | Requires Grok (xAI) API key                             |
| DeepSeek     | DeepSeek Chat     | ✅ Yes           | Requires DeepSeek API key                               |
| Alibaba      | Qwen Flash        | ✅ Yes           | Requires Alibaba Cloud API key                          |


## 🧩 Features
1. Density Functional Theory (DFT) Simulations
  - 1.1 Structure Preparation & Manipulation
    - 1.1.1 Generate POSCAR from chemical formula
    - 1.1.2 Convert POSCAR coordinates (Direct <-> Cartesian)
    - 1.1.3 Convert structure file formats (CIF, POSCAR, XYZ)
    - 1.1.4 Generate structures with defects (Vacancies, Substitutions, Interstitials)
    - 1.1.5 Generate supercells
    - 1.1.6 Generate Special Quasirandom Structures (SQS)
    - 1.1.7 Generate surface slabs
    - 1.1.8 Generate interface structures
    - 1.1.9 Visualize structures
  
  - 1.2 VASP Input File Preparation
    - 1.2.1 Prepare full VASP input files (INCAR, KPOINTS, POTCAR, POSCAR)
    - 1.2.2 Generate INCAR templates
      - MPMetalRelaxSet: suggested for metallic structure relaxation
      - MPRelaxSet: suggested for structure relaxation
      - MPStaticSet: suggested for static calculations
      - MPNonSCFBandSet: suggested for non-self-consistent field calculations (Band structure)
      - MPNonSCFDOSSet: suggested for non-self-consistent field calculations (Density of States)
      - MPMDSet: suggested for molecular dynamics simulations
    - 1.2.3 Generate KPOINTS with specified accuracy
    - 1.2.4 Generate HPC job submission script
  
  - 1.3 Standard VASP Workflow Preparation
    - 1.3.1 Convergence test (ENCUT, KPOINTS)
    - 1.3.2 Equation of State (EOS)
    - 1.3.3 Elastic constants calculations
    - 1.3.4 Ab-initio Molecular Dynamics (AIMD)
    - 1.3.5 Nudged Elastic Band (NEB) calculations
    - 1.3.6 DOS and band structure generation and local VASP execution
  
  - 1.4 Standard VASP Workflow Output Analysis
    - 1.4.1 Convergence test analysis
    - 1.4.2 Equation of State (EOS) analysis
    - 1.4.3 Elastic constants analysis 
    - 1.4.4 Ab-initio Molecular Dynamics (AIMD) analysis
    - 1.4.5 Nudged Elastic Band (NEB) analysis
    - 1.4.6 DOS, band gap and transport graph analysis

2. Fast Simulations Using Machine Learning Potentials (MLPs)
  - Supported MLPs:
    - 2.1 SevenNet
    - 2.2 CHGNet
    - 2.3 Orb-v3
    - 2.4 MatSim
  - Implemented Simulations for all MLPs:
    - Single Point Energy Calculation
    - Equation of State (EOS) Calculation
    - Elastic Constants Calculation
    - Molecular Dynamics Simulation (NVT)

3. Simple Machine Learning for Materials Science
  - 3.1 Data Preparation & Feature Analysis
    - 3.1.1 Feature analysis and visualization
    - 3.1.2 Dimensionality reduction (if too many features)
    - 3.1.3 Data augmentation (if limited data)
  - 3.2 Model Design & Hyperparameter Tuning
  - 3.3 Model Training & Evaluation
  - 3.4 Model Retraining with New Data
  - 3.5 Pre-trained Model Applications
    - 3.5.1 Mechanical Properties Prediction in Sc-modified Al-Mg-Si Alloys
    - 3.5.2 Phase Stability & Elastic Properties Prediction in Al-Co-Cr-Fe-Ni High-Entropy Alloys

## 🐞 Issues and Suggestions
Found a bug? Have a feature request?  
Please open an issue here: [https://github.com/Sam-Guessoum/Masgent-Pro-Sam/issues](https://github.com/aguang5241/masgent/issues)

## 📚 Cite Us
If you use Masgent in your research, please cite the following reference:
  ```
  @misc{liu2025masgentaiassistedmaterialssimulation,
    title={Masgent: An AI-assisted Materials Simulation Agent}, 
    author={Guanghen Liu and Songge Yang and Yu Zhong},
    year={2025},
    eprint={2512.23010},
    archivePrefix={arXiv},
    primaryClass={physics.comp-ph},
    url={https://arxiv.org/abs/2512.23010}, 
  }
  ```

## 🙏 Acknowledgements
Masgent builds on the open-source materials ecosystem, including **ASE**, **Pymatgen**, **Icet**, and modern **Machine Learning Potentials**. We thank the developers of these tools for making advanced materials simulation possible.
