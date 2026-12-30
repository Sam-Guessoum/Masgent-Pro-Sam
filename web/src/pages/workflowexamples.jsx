import React, { useEffect, useState } from 'react';
import { api } from '../api.js';
import { Icon } from '../ui.jsx';

/**
 * Example results of the Q_Infinite AIMD and NEB workflows, shown on the AIMD and NEB pages. The text is written
 * for Masgent; the figures stay in the private Q_Infinite repository and the server sends them only to signed-in users.
 */

const AUTO = 'auto';      // written by every Masgent job of this workflow
const SCRIPT = 'script';  // written by a separate Q_Infinite script that Masgent jobs do not run

const sources = {
  yang2023: 'S. Yang et al., J. Power Sources 576 (2023) 233200, doi:10.1016/j.jpowsour.2023.233200',
  lnoOriginals: 'C1 Y. Shen et al., Phys. Chem. Chem. Phys. 12 (2010) 15124 (dense ceramic) · D2 S. Skinner, J. Kilner, Solid State Ionics 135 (2000) 709 (dense ceramic) · '
    + 'D3 M. Burriel et al., J. Phys. Chem. C 120 (2016) 17927 (single crystal) · D4 J. Song et al., J. Mater. Chem. A 8 (2020) 22206 (dense ceramic) · '
    + 'D5 “Smith et al. (2006)”, named in the figure legend of Yang et al. without a matching reference',
};

const AIMD = [
  {
    id: 'lno', label: 'La₂NiO₄₊δ · oxygen',
    title: 'Oxygen diffusion in La₂NiO₄₊δ, with an experimental overlay',
    intro: 'AIMD of La₃₆Ni₁₈O₇₄: La₂NiO₄₊δ with δ = 0.111, two interstitial oxygens in 18 formula units. PBE+U with U = 6.2 eV on Ni, ferromagnetic, '
      + 'oxygen as the mobile ion, 1000 to 1800 K in steps of 200 K. Each temperature runs 20 ps, and the last 16 ps are used for the mean-squared displacement (MSD).',
    settings: [
      ['Structure', 'La2NiO4 from the examples. The run used 9 copies of the 14-atom cell (126 atoms); the bundled cell has 28 atoms, so Supercell size 4 gives the closest cell (112 atoms)'],
      ['Temperatures', '1000, 1200, 1400, 1600, 1800'],
      ['MD steps · equilibration · time step', '10000 · 2000 · 2 fs (20 ps, of which 16 ps production)'],
      ['Defects', 'Interstitial O, 2 sites; cell charge 0'],
      ['Mobile element · charge', 'O · −2'],
      ['ENCUT · PBE+U · spin', '520 eV · Automatic (U on Ni) · Automatic (ferromagnetic)'],
    ],
    sections: [
      { title: 'Oxygen mean-squared displacement', figure: ['AIMD/examples/La-Ni-O/results/MSD_comparison_O.png', 'Total O mean-squared displacement against lag time at 1000 to 1800 K', AUTO],
        text: 'Every curve jumps to 0.2 to 0.35 Å² within the first 0.1 ps (vibration) and then grows slowly. The 1000 K curve is almost flat, 1200 K and 1400 K nearly '
          + 'coincide up to about 10 ps, and 1600 K and 1800 K are close to each other. The curves are not cleanly ordered with temperature because only a few oxygens hop.',
        table: { head: ['T (K)', 'D* (cm²/s)', 'R² of the MSD fit'],
          rows: [['1000', '8.9 × 10⁻⁸', '0.90'], ['1200', '7.8 × 10⁻⁷', '1.00'], ['1400', '5.5 × 10⁻⁷', '0.99'], ['1600', '1.4 × 10⁻⁶', '0.99'], ['1800', '1.5 × 10⁻⁶', '1.00']] } },
      { title: 'Arrhenius plot of the diffusion coefficient', figure: ['AIMD/examples/La-Ni-O/results/Arrhenius_Diffusion.png', 'Arrhenius plot of the O tracer diffusion coefficient with experimental data', AUTO],
        text: 'log₁₀ D* against 1000/T with the linear fit and the value extrapolated to 300 K. The fit gives an activation energy of **0.52 ± 0.13 eV** (R² = 0.83). '
          + 'Read it with care: only the two interstitials and the lattice oxygens they displace hop, so there are few hops per temperature and the real statistical error is much larger '
          + 'than the error bars, which only reflect the MSD fit. That is also why D at 1400 K is lower than at 1200 K.\n\n'
          + 'The experimental tracer curves D2 to D5 were added from the example’s own data file. Masgent jobs leave the experimental overlay out, so your plot shows the calculated points and fit only.' },
      { title: 'Arrhenius plot of the conductivity', figure: ['AIMD/examples/La-Ni-O/results/Arrhenius_Conductivity.png', 'Arrhenius plot of the Nernst-Einstein conductivity with an experimental series', AUTO],
        text: 'log₁₀(σT) against 1000/T. σ is the Nernst–Einstein conductivity from D*, using all oxygens and no Haven ratio. The experimental series C1 is not defined the same way, '
          + 'so it is shown but not compared quantitatively.' },
      { title: 'Where the oxygen ions go', gallery: {
          files: t => [`AIMD/examples/La-Ni-O/results/trajectory/trajectory_T${t}.png`, `AIMD/examples/La-Ni-O/results/trajectory/trajectory_T${t}.gif`],
          items: [['1000', '2 of 74', '1.9'], ['1200', '7 of 74', '1.8'], ['1400', '9 of 74', '1.8'], ['1600', '13 of 74', '1.8'], ['1800', '17 of 74', '1.8']],
          ion: 'O', start: 4 },
        text: 'The still image shows only the oxygen ions in every sampled production frame (500 frames), wrapped into the cell and coloured by time, in the x–y and x–z projections. '
          + 'An ion that only vibrates is a compact cloud of one colour; one that hops leaves a trail between sites. The animation plays the production run with every atom (side view '
          + 'along y), the oxygens in red. An ion counts as moved when it gets farther than the hop distance (0.7 × the median nearest-neighbour O–O distance) from where it started, '
          + 'corrected for drift of the framework. The number grows from 2 of 74 at 1000 K to 17 of 74 at 1800 K; at 1800 K oxygens travel between the planes near z = −3 to −4 Å and z = −9 to −10 Å.',
        made: 'These pictures come from Q_Infinite’s plot_trajectory.py, which reads the merged trajectory (XDATCAR_merged, 80 to 100 MB per temperature). Masgent jobs keep '
          + 'XDATCAR_merged in each temperature folder but do not draw these pictures.' },
    ],
    sources: [`Experimental points digitized from Fig. 7(a) (D) and Fig. 8(a) (σ) of ${sources.yang2023}, which compiled them from: ${sources.lnoOriginals}.`],
  },
  {
    id: 'lizr', label: 'Li₂.₇₅In₀.₇₅Zr₀.₂₅Cl₆ · lithium',
    title: 'Lithium diffusion in Li₂.₇₅In₀.₇₅Zr₀.₂₅Cl₆, compared with experiment',
    intro: 'AIMD of the solid electrolyte Li₂.₇₅In₀.₇₅Zr₀.₂₅Cl₆ with lithium as the mobile ion, at 500 to 900 K with about 36 ps of production per temperature.',
    settings: [
      ['Structure', 'Upload the Li₂.₇₅In₀.₇₅Zr₀.₂₅Cl₆ cell; it is already the simulation cell, so Supercell size 1'],
      ['Temperatures', '500, 600, 700, 800, 900'],
      ['MD steps · equilibration · time step', '20000 · 2000 · 2 fs (40 ps, of which 36 ps production)'],
      ['Defects', 'None'],
      ['Mobile element · charge', 'Li · +1'],
      ['ENCUT · extrapolate to', '520 eV · 300 K'],
    ],
    sections: [
      { title: 'Lithium mean-squared displacement', figure: ['AIMD/examples/Li_In_Zr_Cl/results/MSD_comparison_Li.png', 'Total Li mean-squared displacement against lag time at 600 to 900 K', AUTO],
        text: 'Total Li MSD against lag time, up to about 36 ps, for 600 to 900 K; it grows faster at higher temperature. The 500 K curve is not drawn here; '
          + 'every job also writes one MSD figure per temperature (MSD_Li_T500.png and MSD_directional_Li_T500.png for this one).' },
      { title: 'Arrhenius plot of the diffusion coefficient', figure: ['AIMD/examples/Li_In_Zr_Cl/results/Arrhenius_Diffusion.png', 'Arrhenius plot of the Li diffusion coefficient with a linear fit and 300 K extrapolation', AUTO],
        text: 'Open circles are the AIMD values, the dashed line the fit, and the square the extrapolation to 300 K. The fit over 600 to 900 K gives **0.23 ± 0.05 eV** (R² = 0.92) '
          + 'and D(300 K) ≈ 9 × 10⁻⁸ cm²/s with an uncertainty about as large, so the 300 K value is an order-of-magnitude estimate.\n\n'
          + '**Fitted temperatures.** This example left 500 K out of the fits. Masgent jobs fit every temperature you enter, which corresponds to the “500–900 (all)” row in the table '
          + 'below; leave 500 K out of the temperature list to reproduce the example.' },
      { title: 'Arrhenius plot of the ionic conductivity', figure: ['AIMD/examples/Li_In_Zr_Cl/results/Arrhenius_Conductivity.png', 'Arrhenius plot of the Nernst-Einstein ionic conductivity with a linear fit and 300 K extrapolation', AUTO],
        text: 'log₁₀(σT) against 1000/T, where σ is the Nernst–Einstein conductivity, with the same fit and extrapolation. The blue circle is the room-temperature measurement.',
        table: { head: ['Room-temperature conductivity', 'mS/cm'],
          rows: [['Experiment (Fu et al.)', '5.82'], ['AIMD extrapolation in the same paper (300 K)', '8.8'], ['This example, fit over 600–900 K (300 K)', '7.1 (2.4 to 21 within one standard error)']] } },
      { title: 'How much the result depends on the fitted points',
        text: 'The measurement lies within the range above, but this should not be read as a validation: other choices of points give very different values (all at 298.15 K). '
          + 'About 36 ps per temperature is probably too short; σ at 500 K (0.31 S/cm) is higher than at 600 K (0.27 S/cm). Longer runs, or independent runs at 500 and 600 K, would test this. '
          + 'The calculated value has no Haven ratio, and the measured one can also depend on the sample (density, grain boundaries).',
        table: { head: ['Temperatures fitted (K)', 'Eₐ (eV)', 'R²', 'σ (mS/cm)'],
          rows: [['600–900 (used here)', '0.23', '0.92', '6.8'], ['500–900 (all)', '0.17', '0.88', '31'], ['500, 700, 800, 900', '0.15', '0.99', '50'], ['700–900', '0.13', '0.92', '77']] } },
      { title: 'Where the lithium ions go', gallery: {
          files: t => [`AIMD/examples/Li_In_Zr_Cl/results/trajectory/trajectory_T${t}.png`, `AIMD/examples/Li_In_Zr_Cl/results/trajectory/trajectory_T${t}.gif`],
          items: [['500', '22 of 22', '2.4'], ['600', '22 of 22', '2.4'], ['700', '22 of 22', '2.5'], ['800', '22 of 22', '2.4'], ['900', '22 of 22', '2.4']],
          ion: 'Li', start: 4 },
        text: 'In this fast conductor every lithium ion moves farther than the hop distance, even at 500 K, matching the large diffusion coefficient (6.8 × 10⁻⁶ cm²/s at 500 K). '
          + 'The temperatures differ in how far and how often the ions move: the spread of points between the sites grows from 500 to 900 K.',
        made: 'Drawn by Q_Infinite’s plot_trajectory.py from XDATCAR_merged; Masgent jobs keep that file but do not draw these pictures.' },
    ],
    sources: ['J. Fu, S. Yang et al., J. Power Sources 556 (2023) 232465, doi:10.1016/j.jpowsour.2022.232465: 5.82 mS/cm at room temperature for the same composition (plotted at 298.15 K).'],
  },
];

const NEB = [
  {
    id: 'al', label: 'Al · vacancy hop',
    title: 'Vacancy mechanism: self-diffusion in fcc Al',
    intro: 'A nearest-neighbour vacancy hop in fcc Al. The cell is a 4 × 4 × 4 supercell of the fcc primitive cell (64 sites, a = 11.428 Å, 60° angles) with one vacancy, '
      + 'so the endpoints have 63 atoms and the perfect cell 64. Because the host is a single element and the perfect cell is given, the workflow recognises a vacancy hop and uses the vacancy '
      + 'model: D* = f c_v Γ Σ|u|²/6, with the thermal vacancy concentration c_v = exp(−[H_f + ΔF_vib,f]/kT). The vacancy carries no ionic charge, so no conductivity is reported.',
    settings: [
      ['Initial · final structure', 'Upload the two 63-atom endpoints (the atom next to the vacancy moved into it)'],
      ['Perfect cell', 'Upload the 64-atom cell. Needed here: without it a metal gives only a hop rate'],
      ['Intermediate images · cell charge', '5 · 0'],
      ['Frequencies and transport', 'Start automatically'],
      ['MACE Python on the cluster', 'Gives the formation entropy S_f = 2.47 k_B used below. Without it S_f is 0 and D* comes out about 12 times lower'],
    ],
    sections: [
      { title: 'NEB energy profile', figure: ['neb/examples/Al_vacancy_migration/neb_energy_profile.png', 'NEB energy profile of the Al vacancy hop with a barrier of 0.591 eV', AUTO],
        text: 'Forward and reverse barriers of **0.591 eV**, an endpoint energy difference of −0.14 meV, and image 03 (the climbing image) as the saddle. The profile is symmetric, '
          + 'as expected for a hop between two equivalent vacancy positions. The migration enthalpy used for transport (H_m = 0.576 eV) differs slightly: it comes from the denser-k '
          + '(Γ-centred 8 × 8 × 8) single points on the same structures, which the transport stage runs.',
        table: { head: ['Image', 'ΔE (eV)', 'Al #63 (x, y, z) in Å'],
          rows: [['00 initial', '0.000', '(10.13, 10.13, 12.12)'], ['01', '0.144', '(10.42, 10.42, 12.12)'], ['02', '0.446', '(10.76, 10.76, 12.12)'],
            ['03 climbing image', '0.591', '(11.11, 11.11, 12.12)'], ['04', '0.446', '(11.46, 11.46, 12.12)'], ['05', '0.145', '(11.80, 11.80, 12.12)'], ['06 final', '0.000', '(12.10, 12.10, 12.12)']] } },
      { title: 'Path of the migrating atom', figure: ['neb/examples/Al_vacancy_migration/neb_atom_trajectory.png', 'Trajectory of the migrating Al atom and the spacing of the NEB images', SCRIPT],
        text: 'The workflow finds one migrating atom, Al #63. Left: its path (the z axis is on a 10⁻⁷ Å scale, so the motion is a straight line in the x–y plane). Right: its distance from the '
          + 'initial image. The image spacing is 0.41 Å at the two ends and 0.49 Å in the middle.',
        made: 'Drawn by Q_Infinite’s plot_neb_trajectory.py, which Masgent jobs do not run; the band itself is in the job’s neb folder (00 to 06).' },
      { title: 'Structure of every image', figure: ['neb/examples/Al_vacancy_migration/neb_structures.png', 'Structure of every NEB image with the migrating Al atom', SCRIPT],
        text: 'Views along z of the atomic plane z = 12.12 Å (±0.6 Å) that holds the migrating atom, shown in red with its initial and final positions as dotted circles and its path as a line. '
          + 'At the climbing image it sits half way, in the window formed by four neighbours shared by the two sites. Al #63 moves 2.78 Å, a little less than the nearest-neighbour distance '
          + 'of the perfect lattice (2.857 Å), because the atoms next to the vacancy relax. No other atom moves more than 0.04 Å between the endpoints, or more than 0.19 Å in any image: '
          + 'the four window atoms are pushed 0.19 Å outward at the saddle, 2.63 Å from the migrating atom. This is an isolated single-atom hop.',
        made: 'Drawn by Q_Infinite’s plot_neb_structures.py, which Masgent jobs do not run.' },
      { title: 'Transport', figure: ['neb/examples/Al_vacancy_migration/transport_arrhenius.png', 'Hop rate and tracer diffusion coefficient of Al against 1000/T with experimental fits', AUTO],
        text: 'The transport stage lists every input and where it came from in transport_summary.txt. The Arrhenius fit of D* over 300 to 930 K gives D₀ = 9.52 × 10⁻⁶ m²/s and Q = 1.254 eV.',
        table: { head: ['Quantity', 'Value', 'Source'],
          rows: [['Hop network', 'Fm-3m, z = 12 hops of 2.857 Å, 3D', 'counted on the perfect cell'], ['Correlation factor f', '0.7811 ± 0.0016', 'vacancy random walk (exact fcc value 0.7815)'],
            ['Migration enthalpy H_m', '0.576 eV', 'Γ 8 × 8 × 8 single points'], ['Formation enthalpy H_f', '0.685 eV', 'Γ 8 × 8 × 8 single points, E(N−1) − (N−1)/N E(N)'],
            ['Formation entropy S_f', '2.47 k_B', 'MACE medium-omat-0, harmonic Γ point'], ['Vineyard prefactor ν*', '6.34 THz', 'HTST, finite-difference Hessians of the initial state and saddle'],
            ['Q = H_f + H_m', '1.261 eV', '']] } },
      { title: 'Comparison with experiment', figure: ['neb/examples/Al_vacancy_migration/transport_vs_experiment.png', 'Al vacancy self-diffusion compared with experiment and Mantina 2008, with the ratio to each experiment', SCRIPT],
        text: 'The experimental lines are Arrhenius fits of tracer self-diffusion in Al, evaluated inside each fit’s temperature range (fitted lines, not measured points). The dash-dotted line '
          + 'is the GGA result of Mantina et al. (D₀ = 7.75 × 10⁻⁶ m²/s, Q = 1.27 eV); the dashed line is this result with only S_f replaced by their 1.18 k_B.\n\n'
          + 'With S_f = 2.47 k_B the calculated D* is 0.96 to 4.1 times the experimental fits (geometric mean 2.05); with 1.18 k_B it is 0.26 to 1.13 times (mean 0.56). The activation '
          + 'energy, 1.254 eV, lies within the experimental 1.25 to 1.48 eV. The remaining spread comes mainly from S_f, which enters D* as exp(S_f/k_B); the MACE value has not been checked '
          + 'against DFT defect phonons, so read the factor of about 2 as the uncertainty of this ingredient.',
        made: 'Drawn by compare_experiment.py, which belongs to this example only.' },
    ],
    sources: ['Experimental fits: Table II of M. Mantina et al., Phys. Rev. Lett. 100, 215901 (2008), doi:10.1103/PhysRevLett.100.215901, which lists the primary sources.'],
  },
  {
    id: 'lno', label: 'La₁₆Ni₈O₃₃ · oxygen interstitialcy',
    title: 'Interstitialcy mechanism: oxygen migration in La₁₆Ni₈O₃₃',
    intro: 'Oxygen migration between the two endpoints Masgent offers by default on this page, “NEB initial image (La-Ni-O)” and “NEB final image (La-Ni-O)”. La₁₆Ni₈O₃₃ is '
      + 'La₂NiO₄₊δ with δ = 0.125: one oxygen more than stoichiometric La₁₆Ni₈O₃₂, on an interstitial site of the La₂O₂ rock-salt layer. As a compound without a perfect cell, it uses '
      + 'the general harmonic transition-state theory (HTST) route.',
    settings: [
      ['Initial · final structure', 'NEB initial image (La-Ni-O) · NEB final image (La-Ni-O), the form’s defaults'],
      ['Perfect cell', 'None'],
      ['Intermediate images · cell charge', '5 · 0'],
      ['Frequencies and transport', 'Start automatically'],
    ],
    sections: [
      { title: 'NEB energy profile', figure: ['neb/examples/La16Ni8O33_O_migration/neb_energy_profile.png', 'NEB energy profile with a forward and reverse barrier of 0.800 eV', AUTO],
        text: 'Relative energy of the seven images along the reaction coordinate, with a shape-preserving interpolation of the minimum-energy path. Forward and reverse barriers are both '
          + '**0.800 eV**, the endpoint energy difference is about 0, and image 03 is the saddle.',
        table: { head: ['Image', 'ΔE (eV)', 'O #34 (x, z) in Å', 'O #40 (x, z) in Å'],
          rows: [['00 initial', '0.000', '(7.79, 3.14)', '(5.38, 4.18)'], ['01', '0.132', '(7.61, 3.23)', '(5.14, 4.07)'], ['02', '0.558', '(7.39, 3.41)', '(4.85, 3.85)'],
            ['03 climbing image', '0.800', '(7.12, 3.63)', '(4.57, 3.63)'], ['04', '0.558', '(6.84, 3.85)', '(4.30, 3.41)'], ['05', '0.132', '(6.55, 4.07)', '(4.08, 3.23)'],
            ['06 final', '0.000', '(6.32, 4.18)', '(3.90, 3.14)']] } },
      { title: 'Paths of the migrating atoms', figure: ['neb/examples/La16Ni8O33_O_migration/neb_two_atom_trajectory.png', 'Trajectories of the two migrating oxygen atoms and the spacing of the NEB images', SCRIPT],
        text: 'The workflow finds two migrating atoms, O #34 and O #40. Left: their paths (the y axis is on a 10⁻⁵ Å scale, so the motion is in the x–z plane). Right: distance from the initial '
          + 'image. The step between images is 0.21 to 0.26 Å at the ends and 0.35 to 0.37 Å in the middle: the atoms move fastest through the saddle region.',
        made: 'Drawn by Q_Infinite’s plot_neb_trajectory.py, which Masgent jobs do not run.' },
      { title: 'Structure of every image', figure: ['neb/examples/La16Ni8O33_O_migration/neb_structures.png', 'Structure of every NEB image with the migrating oxygen atoms, La16Ni8O33', SCRIPT],
        text: 'Side views along y of the plane y = 1.95 Å (±0.6 Å) that holds both migrating oxygens (La purple, Ni blue, O pink, the migrating O red). Dotted circles mark their initial and '
          + 'final positions, the red line their path, and orange rings the other atoms that move more than 0.4 Å. The two oxygens move together, each by 1.81 Å: both by −1.47 Å along x, '
          + 'one up and one down by 1.04 Å, so they swap the heights z = 3.14 and 4.18 Å. At the climbing image they are at the same height, 3.63 Å, and 2.55 Å apart in x.\n\n'
          + 'This is **not an isolated hop**: nine oxygens move more than 0.4 Å. Besides #34 and #40, #38 moves 0.94 Å, and six more (#33, #35, #36, #37, #46, #48) about 0.5 Å. '
          + 'La moves at most 0.12 Å and Ni 0.05 Å, so the cation framework stays while a group of oxygens shifts; the 0.800 eV barrier belongs to that collective displacement.',
        made: 'Drawn by Q_Infinite’s plot_neb_structures.py, which Masgent jobs do not run.' },
      { title: 'Why it is an interstitialcy mechanism',
        text: 'The site of each migrating oxygen follows from its distance to the nearest Ni. The interstitial oxygen #34 pushes the apical oxygen #40 of a NiO₆ octahedron into the '
          + 'neighbouring interstitial site and takes its apical position. The defect moves by one site, but no single atom makes that whole jump: this is the interstitialcy (push-out) mechanism. '
          + 'In every image all other oxygens keep a Ni neighbour within 2.4 Å, so none leaves its lattice site.',
        table: { head: ['Image', 'O #34', 'O #40'],
          rows: [['00 initial', 'interstitial: nearest Ni 3.73 Å, four La neighbours', 'apical: Ni–O 2.19 Å'], ['03 climbing image', 'nearest Ni 3.10 Å', 'nearest Ni 3.10 Å'],
            ['06 final', 'apical: Ni–O 2.19 Å', 'interstitial: nearest Ni 3.73 Å, four La neighbours']] } },
      { title: 'HTST transport', figure: ['neb/examples/La16Ni8O33_O_migration/transport_arrhenius.png', 'HTST hop rate, diffusion coefficient and conductivity against 1000/T compared with experimental data sets', AUTO],
        text: 'With Eₐ = 0.800 eV and an attempt frequency of 7.14 × 10¹³ Hz: hop rate (left), diffusion coefficient (middle) and σT (right) against 1000/T. The calculated curves lie above '
          + 'the experimental points D2 to D5 and C1. Masgent jobs write this figure without the experimental points.\n\n'
          + 'Compare the diffusion curves with the tracer coefficient D*. Whether C1 is the total electrical or the ionic conductivity has not been checked against the original paper, so '
          + 'compare it with the calculated conductivity with care. One D2 point near 1000/T = 1.02 is the least certain of the digitized points.' },
    ],
    sources: [`Experimental points digitized from Fig. 7(a) (D) and Fig. 8(a) (σ) of ${sources.yang2023}, which compiled them from: ${sources.lnoOriginals}. Cite the original papers and that article.`],
  },
];

export const WORKFLOW_EXAMPLES = { generate_vasp_workflow_of_aimd: AIMD, generate_vasp_workflow_of_neb: NEB };

/** Paragraphs with **bold**; nothing else, so the asterisk of D* stays as it is. */
function Text({ text }) {
  return text.split(/\n{2,}/).map((block, i) => <p key={i}>{block.split(/(\*\*[^*]+\*\*)/).map((part, j) =>
    part.startsWith('**') && part.endsWith('**') && part.length > 4 ? <strong key={j}>{part.slice(2, -2)}</strong> : part)}</p>);
}

const figureUrl = file => './api/cluster/examples/' + file.split('/').map(encodeURIComponent).join('/');
const fileName = file => file.split('/').pop();

function Made({ kind, note }) {
  if (kind === AUTO) return <span className="badge badge-success">Every Masgent job writes this figure</span>;
  return <span className="badge badge-muted" title={note}>Not made by Masgent jobs</span>;
}

function Figure({ file, alt, kind, note, available }) {
  if (!available.has(file)) return <p className="muted">This figure is not available on this server ({fileName(file)}).</p>;
  const url = figureUrl(file);
  return <figure className="example-figure">
    <a href={url} target="_blank" rel="noreferrer"><img src={url} alt={alt} loading="lazy" width="100%" /></a>
    <figcaption><small className="muted">{fileName(file)} · <a href={url} download={fileName(file)}>Download</a></small>{kind && <> <Made kind={kind} note={note} /></>}</figcaption>
  </figure>;
}

function Table({ head, rows }) {
  return <div className="example-table"><table className="calculation-table">
    <thead><tr>{head.map(cell => <th key={cell} scope="col">{cell}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row[0]}>{row.map((cell, i) => <td key={i}>{cell}</td>)}</tr>)}</tbody>
  </table></div>;
}

/** One picture per temperature: the still image or the animation, chosen with buttons. */
function Gallery({ gallery, made, available }) {
  const [index, setIndex] = useState(gallery.start ?? 0);
  const [animated, setAnimated] = useState(false);
  const [t, moved, hop] = gallery.items[index];
  const [still, animation] = gallery.files(t);
  return <div className="stack">
    <div className="presets" role="group" aria-label="Temperature">{gallery.items.map(([temperature], i) =>
      <button key={temperature} type="button" className="preset" aria-pressed={i === index} onClick={() => setIndex(i)}>{temperature} K</button>)}</div>
    <div className="segmented small" role="radiogroup" aria-label="Picture">
      <button type="button" role="radio" aria-checked={!animated} onClick={() => setAnimated(false)}>Positions</button>
      <button type="button" role="radio" aria-checked={animated} onClick={() => setAnimated(true)}>Animation</button>
    </div>
    <p className="field-hint">{t} K: {moved} {gallery.ion} ions moved farther than the hop distance of {hop} Å.</p>
    <Figure file={animated ? animation : still} alt={`${gallery.ion} ${animated ? 'animation of the production run' : 'positions in two projections'} at ${t} K`}
      kind={SCRIPT} note={made} available={available} />
  </div>;
}

function Example({ example, available }) {
  return <div className="stack example-body">
    <div><h3>{example.title}</h3><p>{example.intro}</p></div>
    <div className="example-settings">
      <strong>Settings in Masgent’s form</strong>
      <dl className="kv">{example.settings.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    </div>
    {example.sections.map(section => <section key={section.title} className="stack example-section">
      <h4>{section.title}</h4>
      {section.figure && <Figure file={section.figure[0]} alt={section.figure[1]} kind={section.figure[2]} note={section.made} available={available} />}
      {section.gallery && <Gallery gallery={section.gallery} made={section.made} available={available} />}
      <div className="example-text"><Text text={section.text} /></div>
      {section.made && <p className="field-hint example-made"><Icon name="info" size={13} /><span>{section.made}</span></p>}
      {section.table && <Table {...section.table} />}
    </section>)}
    {example.sources?.length > 0 && <div className="example-sources"><strong>Sources</strong>{example.sources.map(text => <p key={text} className="field-hint">{text}</p>)}</div>}
  </div>;
}

/** The Examples section of the AIMD or NEB page; `fallback` is shown when this server cannot read the example figures. */
export function WorkflowExamples({ toolId, fallback }) {
  const examples = WORKFLOW_EXAMPLES[toolId];
  const [available, setAvailable] = useState(null);
  const [selected, select] = useState(0);
  useEffect(() => {
    let current = true;
    api('/cluster/examples').then(data => { if (current) setAvailable(new Set(data.available)); })
      .catch(() => { if (current) setAvailable(new Set()); });
    return () => { current = false; };
  }, []);
  if (!examples) return fallback;
  if (available && !available.size) return fallback;
  const example = examples[selected];
  return <details className="card inset workflow-examples">
    <summary><strong>Examples</strong> <span className="muted">· {examples.map(item => item.label).join(' · ')}</span></summary>
    <div className="stack">
      <div className="presets" role="tablist" aria-label="Example">{examples.map((item, i) =>
        <button key={item.id} type="button" role="tab" className="preset" aria-selected={i === selected} aria-pressed={i === selected}
          onClick={() => select(i)}>{item.label}</button>)}</div>
      <p className="field-hint">Results of finished Q_Infinite runs, the workflow Masgent submits. Figures marked as written by every job appear in your own job’s files when it finishes.</p>
      {available ? <Example key={example.id} example={example} available={available} />
        : <p className="muted" role="status"><span className="spinner" /> Loading the examples…</p>}
    </div>
  </details>;
}
