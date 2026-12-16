"""Design-point sizing of compact plate-fin heat exchangers.

Scope of this version
---------------------
- Two-stream, pure counterflow, plate-fin core.
- Gas on both sides (properties from CoolProp), e.g. a recuperator.
- The same fin surface on both sides and alternating layers (hot/cold/hot...),
  so both sides have the same free-flow area A_c, wetted area A and length L.
- Offset strip fins, Manglik & Bergles (1995) j and f correlations.

Method (Shah's core design method)
----------------------------------
The cycle fixes the duty (UA) and the allowed relative pressure drop on one
side. The function finds the mass velocity G that meets both at once, then
derives the geometry. The other side's pressure drop is a result.

All quantities are in SI units (K, Pa, J/kg, kg/s, m).

References
----------
- Kays, W.M., London, A.L. (1984). Compact Heat Exchangers, 3rd ed.
  Surface 1/8-15.61, p. 243.
- Manglik, R.M., Bergles, A.E. (1995). Exp. Thermal Fluid Sci. 10, 171-180.
- Shah, R.K., Sekulic, D.P. (2003). Fundamentals of Heat Exchanger Design.
- Linde Engineering (2019). Aluminium plate-fin heat exchangers (block sizes).
"""

from dataclasses import dataclass

import numpy as np
import CoolProp.CoolProp as CP


# ==========================================================================
# Inputs: streams, surface, material, limits
# ==========================================================================
@dataclass
class Stream:
    """One side of the heat exchanger, SI units."""

    m: float  # mass flow, kg/s
    T_in: float  # K
    T_out: float  # K
    p_in: float  # Pa
    p_out: float  # Pa
    h_in: float  # J/kg
    h_out: float  # J/kg
    fluid: str = "Air"  # CoolProp fluid name
    component: str = ""  # label of the heat exchanger (used in the report)


def _stream_from_connections(c_in, c_out):
    """Build a Stream from two TESPy connections (inlet, outlet).

    - Values are read with .val_SI, so any network units work.
    - The fluid is read from the inlet connection (pure fluids only; TESPy
      fluid names such as "air" are valid CoolProp names).
    - The component label is the component the inlet enters, e.g. "REC HX".
    """
    fluids = {name: x for name, x in c_in.fluid.val.items() if x > 1e-10}
    if len(fluids) != 1:
        raise NotImplementedError(
            f"size_HX supports pure fluids only, got {fluids} at {c_in.label}"
        )
    return Stream(
        m=c_in.m.val_SI,
        T_in=c_in.T.val_SI,
        T_out=c_out.T.val_SI,
        p_in=c_in.p.val_SI,
        p_out=c_out.p.val_SI,
        h_in=c_in.h.val_SI,
        h_out=c_out.h.val_SI,
        fluid=next(iter(fluids)),
        component=c_in.target.label,
    )


def _as_stream(side):
    """Accept a Stream or a pair [inlet connection, outlet connection]."""
    if isinstance(side, Stream):
        return side
    c_in, c_out = side
    return _stream_from_connections(c_in, c_out)


@dataclass(frozen=True)
class OffsetStripFin:
    """Offset strip fin surface. Default: Kays & London 1/8-15.61.

    Name code: "1/8" = strip length in inches, "15.61" = fins per inch.
    """

    b: float = 6.35e-3  # plate spacing (fin height), m
    fins_per_m: float = 15.61 / 0.0254
    t: float = 0.102e-3  # fin thickness, m
    l: float = 3.175e-3  # strip length, m
    name: str = "K&L 1/8-15.61"

    # --- geometry of one repeating cell (one channel, one strip long) ------
    @property
    def p_f(self):  # fin pitch
        return 1 / self.fins_per_m

    @property
    def s(self):  # free spacing between fins
        return self.p_f - self.t

    @property
    def h(self):  # free fin height
        return self.b - self.t

    @property
    def A_cell(self):
        """Wetted area of one cell: plate + web faces (2sl), two wall faces
        (2hl), wall strip ends (2th), half-exposed web edges (ts)."""
        s, h, t, l = self.s, self.h, self.t, self.l
        return 2 * (s * l + h * l + t * h) + t * s

    @property
    def A_prim(self):  # primary area (plate + brazed web)
        return 2 * self.s * self.l

    @property
    def fin_fraction(self):  # A_fin / A
        return 1 - self.A_prim / self.A_cell

    @property
    def D_h(self):  # hydraulic diameter (M&B definition)
        return 4 * self.s * self.h * self.l / self.A_cell

    @property
    def beta(self):  # area density between plates, m2/m3
        return self.A_cell / (self.p_f * self.b * self.l)

    @property
    def area_per_plate(self):
        """Wetted area of one side per m2 of parting sheet (= beta*b/2)."""
        return self.A_cell / (2 * self.p_f * self.l)

    # --- Manglik & Bergles ratios and correlations ---------------------------
    @property
    def ratios(self):
        return self.s / self.h, self.t / self.l, self.t / self.s  # alpha, delta, gamma

    def j(self, Re):
        """Colburn factor j = St Pr^(2/3)."""
        a, d, g = self.ratios
        return (
            0.6522
            * Re**-0.5403
            * a**-0.1541
            * d**0.1499
            * g**-0.0678
            * (1 + 5.269e-5 * Re**1.340 * a**0.504 * d**0.456 * g**-1.055) ** 0.1
        )

    def f(self, Re):
        """Fanning friction factor."""
        a, d, g = self.ratios
        return (
            9.6243
            * Re**-0.7422
            * a**-0.1856
            * d**0.3053
            * g**-0.2659
            * (1 + 7.669e-8 * Re**4.429 * a**0.920 * d**3.767 * g**0.236) ** 0.1
        )

    # --- fin and surface efficiency ------------------------------------------
    def fin_efficiency(self, h_conv, k):
        """Straight fin fed from both plates (insulated midplane).
        m^2 = 2h/(k t) (1 + t/l): the (1 + t/l) term adds the strip ends."""
        m = np.sqrt(2 * h_conv / (k * self.t) * (1 + self.t / self.l))
        L_c = self.b / 2 - self.t
        return np.tanh(m * L_c) / (m * L_c)

    def surface_efficiency(self, h_conv, k):
        """eta_o = 1 - (A_fin/A)(1 - eta_f)."""
        return 1 - self.fin_fraction * (1 - self.fin_efficiency(h_conv, k))


@dataclass(frozen=True)
class Material:
    name: str
    k: float  # thermal conductivity, W/m/K


STAINLESS_STEEL = Material("stainless steel", 16.0)


@dataclass(frozen=True)
class Limits:
    """Thresholds for the realism checks.

    Block sizes: Linde brazed plate-fin data sheet (2019), maximum per single
    block (aluminium; no published limits found for brazed stainless steel,
    so these are an optimistic upper bound).
    L_over_W_min: engineering judgement. Counterflow distributors at both
    ends need a length of the order of the block width.
    """

    Re_min: float = 120.0  # Manglik & Bergles validity
    Re_max: float = 1.0e4
    W_block_max: float = 1.5  # m
    H_block_max: float = 3.4  # m
    L_block_max: float = 8.2  # m
    L_over_W_min: float = 1.0  # -


# ==========================================================================
# Helpers
# ==========================================================================
def _side_data(st):
    """Capacity rate, duty and mean properties of one side."""
    C = st.m * (st.h_out - st.h_in) / (st.T_out - st.T_in)  # W/K
    T_m, p_m = 0.5 * (st.T_in + st.T_out), 0.5 * (st.p_in + st.p_out)
    rho = CP.PropsSI("D", "T", T_m, "P", p_m, st.fluid)
    mu = CP.PropsSI("V", "T", T_m, "P", p_m, st.fluid)
    k = CP.PropsSI("L", "T", T_m, "P", p_m, st.fluid)
    cp = CP.PropsSI("C", "T", T_m, "P", p_m, st.fluid)
    return dict(
        m=st.m,
        C=C,
        Q=abs(st.m * (st.h_out - st.h_in)),
        T_in=st.T_in,
        T_out=st.T_out,
        p_in=st.p_in,
        T_m=T_m,
        p_m=p_m,
        rho=rho,
        mu=mu,
        Pr=cp * mu / k,
        cp_eff=C / st.m,
    )


def _counterflow_ntu(eps, Cr):
    """Inverse of the counterflow epsilon-NTU relation."""
    if abs(1 - Cr) < 1e-6:
        return eps / (1 - eps)
    return np.log((1 - eps * Cr) / (1 - eps)) / (1 - Cr)


def _performance(G, side, surface, k_wall):
    """Re, j, f, h, eta_f, eta_o of one side at mass velocity G."""
    Re = G * surface.D_h / side["mu"]
    j, f = surface.j(Re), surface.f(Re)
    h = j * G * side["cp_eff"] * side["Pr"] ** (-2 / 3)
    return dict(
        G=G,
        Re=Re,
        j=j,
        f=f,
        h=h,
        eta_f=surface.fin_efficiency(h, k_wall),
        eta_o=surface.surface_efficiency(h, k_wall),
    )


# ==========================================================================
# Main function
# ==========================================================================
def size_HX(
    hot,
    cold,
    dpp,
    fixed_side="cold",
    surface=OffsetStripFin(),
    material=STAINLESS_STEEL,
    t_plate=0.5e-3,
    limits=Limits(),
    tol=1e-8,
    max_iter=100,
    report=False,
):
    """Size a counterflow plate-fin heat exchanger at design point.

    Parameters
    ----------
    hot, cold : [inlet, outlet] TESPy connections, or Stream
        The two sides, e.g. hot=[c3, c4], cold=[c0, c1]. A Stream object
        (SI states built by hand) is also accepted, e.g. for tests.
    dpp : float
        Allowed relative pressure drop (dp / p_in) on `fixed_side`.
    fixed_side : {"cold", "hot"}
        Side whose pressure drop is imposed; the other side's follows.
    surface : OffsetStripFin
        Fin surface, the same on both sides.
    material : Material
        Fin and parting-sheet material.
    t_plate : float
        Parting sheet thickness, m.
    limits : Limits
        Thresholds for the realism checks.
    report : bool
        If True, print a readable summary (print_report) before returning.
        Its title is the label of the TESPy component.

    Returns
    -------
    dict with keys
        "pr_hot", "pr_cold" : pressure ratios (outlet/inlet), as in TESPy
                              (pr1 = hot side, pr2 = cold side)
        "thermal"  : Q, eps, NTU, UA, Cr
        "hot", "cold" : Re, j, f, h, eta_f, eta_o, G, dp, dpp, pr, ntu
        "geometry" : A_side, A_c, L, A_fr, V_core, sigma, A_plate
        "blocks"   : n, W, H, L, layers per side per block
        "flags"    : list of warnings (empty if none)
        "iterations" : number of iterations of the core design loop
    """
    if fixed_side not in ("cold", "hot"):
        raise ValueError("fixed_side must be 'cold' or 'hot'")
    hot, cold = _as_stream(hot), _as_stream(cold)
    sides = {"hot": _side_data(hot), "cold": _side_data(cold)}
    other_side = "hot" if fixed_side == "cold" else "cold"
    fx, ot = sides[fixed_side], sides[other_side]

    # --- 1) thermal requirement (epsilon-NTU, counterflow) -----------------
    Q = sides["hot"]["Q"]
    C_min = min(fx["C"], ot["C"])
    C_max = max(fx["C"], ot["C"])
    Cr = C_min / C_max
    eps = Q / (C_min * (sides["hot"]["T_in"] - sides["cold"]["T_in"]))
    NTU = _counterflow_ntu(eps, Cr)
    UA = NTU * C_min

    # --- 2) surface quantities ----------------------------------------------
    k_w = material.k
    R_wall = t_plate / k_w  # per m2 of parting sheet
    A_per_plate = surface.area_per_plate

    # Same A_c on both sides -> G_other = G_fixed * m_other / m_fixed
    m_ratio = ot["m"] / fx["m"]
    dp_fixed = dpp * fx["p_in"]

    # --- 3) core design iteration (Shah) ------------------------------------
    ntu_fx = 2 * UA / fx["C"]  # first guess: equal resistances
    perf_fx = dict(j=surface.j(1000.0), f=surface.f(1000.0), eta_o=0.8)
    G_old = 0.0
    for it in range(1, max_iter + 1):
        G = np.sqrt(
            2
            * fx["rho"]
            * dp_fixed
            * perf_fx["eta_o"]
            * (perf_fx["j"] / perf_fx["f"])
            / (fx["Pr"] ** (2 / 3) * ntu_fx)
        )
        perf = {
            fixed_side: _performance(G, fx, surface, k_w),
            other_side: _performance(G * m_ratio, ot, surface, k_w),
        }
        perf_fx = perf[fixed_side]
        # 1/UA = (1/A) [1/(eta_o h)_hot + 1/(eta_o h)_cold + R_wall/A_per_plate]
        R_sum = (
            1 / (perf["hot"]["eta_o"] * perf["hot"]["h"])
            + 1 / (perf["cold"]["eta_o"] * perf["cold"]["h"])
            + R_wall / A_per_plate
        )
        A_side = UA * R_sum
        ntu_fx = perf_fx["eta_o"] * perf_fx["h"] * A_side / fx["C"]
        if abs(G - G_old) < tol * G:
            break
        G_old = G
    else:
        raise RuntimeError(
            f"size_HX: core design did not converge in {max_iter} iterations"
        )

    # --- 4) geometry ---------------------------------------------------------
    A_c = fx["m"] / G  # free-flow area, one side
    L = A_side * surface.D_h / (4 * A_c)  # from D_h = 4 A_c L / A
    for name, sd in sides.items():
        p = perf[name]
        p["dp"] = p["f"] * (4 * L / surface.D_h) * p["G"] ** 2 / (2 * sd["rho"])
        p["dpp"] = p["dp"] / sd["p_in"]
        p["pr"] = 1 - p["dpp"]
        p["ntu"] = p["eta_o"] * p["h"] * A_side / sd["C"]

    sigma = (surface.s * surface.h / surface.p_f) / (2 * (surface.b + t_plate))
    A_fr = A_c / sigma  # frontal area, whole core
    V_core = A_fr * L
    A_plate = A_side / A_per_plate  # parting-sheet area

    # --- 5) block layout: identical blocks in parallel ------------------------
    W = min(limits.W_block_max, L / limits.L_over_W_min)
    n_blocks = int(np.ceil(A_fr / (W * limits.H_block_max)))
    H = A_fr / (n_blocks * W)
    layers = H / (2 * (surface.b + t_plate))  # layers per side, per block

    # --- 6) realism checks ------------------------------------------------------
    flags = []
    for name in ("hot", "cold"):
        Re = perf[name]["Re"]
        if not limits.Re_min <= Re <= limits.Re_max:
            flags.append(
                f"{name} side Re = {Re:.0f} outside correlation range "
                f"{limits.Re_min:.0f}-{limits.Re_max:.0f}"
            )
    if L > limits.L_block_max:
        flags.append(
            f"flow length L = {L:.2f} m > {limits.L_block_max} m "
            f"-> blocks in series needed"
        )
    if n_blocks > 1:
        flags.append(
            f"{n_blocks} blocks in parallel (manifolded battery: "
            f"extra headers, piping and pressure losses)"
        )

    res = {
        "pr_hot": perf["hot"]["pr"],
        "pr_cold": perf["cold"]["pr"],
        "thermal": dict(
            Q=Q,
            eps=eps,
            NTU=NTU,
            UA=UA,
            Cr=Cr,
            C_hot=sides["hot"]["C"],
            C_cold=sides["cold"]["C"],
        ),
        "hot": perf["hot"],
        "cold": perf["cold"],
        "geometry": dict(
            A_side=A_side,
            A_c=A_c,
            L=L,
            A_fr=A_fr,
            V_core=V_core,
            sigma=sigma,
            A_plate=A_plate,
            D_h=surface.D_h,
            beta=surface.beta,
        ),
        "blocks": dict(n=n_blocks, W=W, H=H, L=L, layers_per_side=layers),
        "flags": flags,
        "iterations": it,
        "component": hot.component or cold.component or "HEAT EXCHANGER",
        "inputs": dict(
            dpp=dpp,
            fixed_side=fixed_side,
            surface=surface.name,
            material=material.name,
            t_plate=t_plate,
        ),
    }
    if report:
        print_report(res)
    return res


def print_report(res):
    """Readable summary of a size_HX result."""
    title = res["component"]
    th, g, bl = res["thermal"], res["geometry"], res["blocks"]
    inp = res["inputs"]
    print(f"\n=== {title}: {inp['surface']}, {inp['material']} ===")
    print(
        f"input: (dp/p)_{inp['fixed_side']} = {inp['dpp']:.3%}   "
        f"converged in {res['iterations']} iterations"
    )
    print(
        f"Q = {th['Q']/1e6:.3f} MW   eps = {th['eps']:.4f}   NTU = {th['NTU']:.2f}   "
        f"UA = {th['UA']/1e3:.1f} kW/K   Cr = {th['Cr']:.4f}"
    )
    print(
        f"\n{'':5} {'G':>6} {'Re':>6} {'j':>8} {'f':>8} {'h':>6} {'eta_o':>6} "
        f"{'ntu':>6} {'dp[Pa]':>7} {'dp/p':>7} {'pr':>7}"
    )
    for name in ("hot", "cold"):
        p = res[name]
        print(
            f"{name:5} {p['G']:6.3f} {p['Re']:6.0f} {p['j']:8.5f} {p['f']:8.5f} "
            f"{p['h']:6.1f} {p['eta_o']:6.3f} {p['ntu']:6.1f} {p['dp']:7.0f} "
            f"{p['dpp']:7.3%} {p['pr']:7.4f}"
        )
    print(
        f"\nA per side = {g['A_side']:.0f} m2   A_c = {g['A_c']:.2f} m2   "
        f"L = {g['L']:.3f} m   A_fr = {g['A_fr']:.2f} m2   V = {g['V_core']:.2f} m3"
    )
    print(
        f"blocks: {bl['n']} in parallel, each W x H x L = "
        f"{bl['W']:.2f} x {bl['H']:.2f} x {bl['L']:.2f} m "
        f"({bl['layers_per_side']:.0f} layers per side)"
    )
    for fl in res["flags"]:
        print(f"  WARNING: {fl}")
