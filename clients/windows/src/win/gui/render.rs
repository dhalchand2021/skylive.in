//! Draws a [`Scene`] with Direct2D and measures text with DirectWrite.
//! One renderer per window; brushes are made per draw (cheap), text formats
//! are cached.

use std::cell::RefCell;
use std::collections::HashMap;

use windows::Win32::Graphics::Direct2D::Common::{
    D2D_RECT_F, D2D_SIZE_F, D2D1_COLOR_F, D2D1_FIGURE_BEGIN_FILLED, D2D1_FIGURE_END_CLOSED, D2D1_GRADIENT_STOP,
};
use windows::Win32::Graphics::Direct2D::{
    D2D1_ANTIALIAS_MODE_ALIASED, D2D1_ANTIALIAS_MODE_PER_PRIMITIVE, D2D1_ARC_SEGMENT, D2D1_ARC_SIZE_LARGE,
    D2D1_CAP_STYLE_ROUND, D2D1_DASH_STYLE_SOLID, D2D1_DRAW_TEXT_OPTIONS_CLIP, D2D1_ELLIPSE, D2D1_EXTEND_MODE_CLAMP,
    D2D1_FACTORY_TYPE_SINGLE_THREADED, D2D1_GAMMA_2_2, D2D1_LINE_JOIN_ROUND, D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES,
    D2D1_RADIAL_GRADIENT_BRUSH_PROPERTIES, D2D1_ROUNDED_RECT, D2D1_STROKE_STYLE_PROPERTIES,
    D2D1_SWEEP_DIRECTION_CLOCKWISE, D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE, D2D1CreateFactory, ID2D1Brush, ID2D1Factory,
    ID2D1Geometry, ID2D1PathGeometry, ID2D1RenderTarget, ID2D1StrokeStyle,
};
use windows::Win32::Graphics::DirectWrite::{
    DWRITE_FACTORY_TYPE_SHARED, DWRITE_FONT_STRETCH_NORMAL, DWRITE_FONT_STYLE_NORMAL, DWRITE_FONT_WEIGHT,
    DWRITE_MEASURING_MODE_NATURAL, DWRITE_PARAGRAPH_ALIGNMENT_CENTER, DWRITE_PARAGRAPH_ALIGNMENT_NEAR,
    DWRITE_TEXT_ALIGNMENT_CENTER, DWRITE_TEXT_ALIGNMENT_LEADING, DWRITE_TEXT_ALIGNMENT_TRAILING, DWRITE_TEXT_METRICS,
    DWRITE_TRIMMING, DWRITE_TRIMMING_GRANULARITY_CHARACTER, DWRITE_WORD_WRAPPING_NO_WRAP, DWRITE_WORD_WRAPPING_WRAP,
    DWriteCreateFactory, IDWriteFactory, IDWriteFontCollection, IDWriteTextFormat,
};
use windows::core::{HSTRING, Interface, w};
use windows_numerics::{Matrix3x2, Vector2};

use crate::ui::draw::{
    Align, Glyph, Measure, Op, Paint, Rect, Scene, drop_body_stops, drop_outline, mix_rgba, shadow_layers,
};
use crate::ui::i18n::tr;
use crate::ui::theme::{BuddyState, Font, Palette, Rgba, hex};

/// Size bits, weight, mono, alignment, wrapping.
type FormatKey = (u32, u16, bool, u8, bool);

pub struct Renderer {
    pub factory: ID2D1Factory,
    dwrite: IDWriteFactory,
    round: ID2D1StrokeStyle,
    ui_family: HSTRING,
    mono_family: HSTRING,
    formats: RefCell<HashMap<FormatKey, IDWriteTextFormat>>,
}

fn color(c: Rgba) -> D2D1_COLOR_F {
    D2D1_COLOR_F {
        r: c.r,
        g: c.g,
        b: c.b,
        a: c.a,
    }
}

fn v(x: f32, y: f32) -> Vector2 {
    Vector2 { X: x, Y: y }
}

fn rectf(r: Rect) -> D2D_RECT_F {
    D2D_RECT_F {
        left: r.x,
        top: r.y,
        right: r.right(),
        bottom: r.bottom(),
    }
}

fn has_family(fonts: &IDWriteFontCollection, name: &HSTRING) -> bool {
    let mut index = 0u32;
    let mut exists = windows::core::BOOL(0);
    // SAFETY: plain out-parameters.
    unsafe { fonts.FindFamilyName(name, &mut index, &mut exists).is_ok() && exists.as_bool() }
}

impl Renderer {
    pub fn new() -> windows::core::Result<Renderer> {
        // SAFETY: factory creation; the objects are owned here.
        unsafe {
            let factory: ID2D1Factory = D2D1CreateFactory(D2D1_FACTORY_TYPE_SINGLE_THREADED, None)?;
            let dwrite: IDWriteFactory = DWriteCreateFactory(DWRITE_FACTORY_TYPE_SHARED)?;
            let round = factory.CreateStrokeStyle(
                &D2D1_STROKE_STYLE_PROPERTIES {
                    startCap: D2D1_CAP_STYLE_ROUND,
                    endCap: D2D1_CAP_STYLE_ROUND,
                    dashCap: D2D1_CAP_STYLE_ROUND,
                    lineJoin: D2D1_LINE_JOIN_ROUND,
                    miterLimit: 10.0,
                    dashStyle: D2D1_DASH_STYLE_SOLID,
                    dashOffset: 0.0,
                },
                None,
            )?;
            let mut fonts = None;
            dwrite.GetSystemFontCollection(&mut fonts, false)?;
            let pick = |want: &str, fallback: &str| {
                let want = HSTRING::from(want);
                match &fonts {
                    Some(f) if has_family(f, &want) => want,
                    _ => HSTRING::from(fallback),
                }
            };
            Ok(Renderer {
                ui_family: pick("Segoe UI Variable Text", "Segoe UI"),
                mono_family: pick("Cascadia Mono", "Consolas"),
                factory,
                dwrite,
                round,
                formats: RefCell::new(HashMap::new()),
            })
        }
    }

    fn format(&self, font: Font, align: Align, wrap: bool) -> windows::core::Result<IDWriteTextFormat> {
        let key = (font.size.to_bits(), font.weight, font.mono, align as u8, wrap);
        if let Some(f) = self.formats.borrow().get(&key) {
            return Ok(f.clone());
        }
        let family = if font.mono { &self.mono_family } else { &self.ui_family };
        // SAFETY: COM calls on objects owned here.
        let f = unsafe {
            let f = self.dwrite.CreateTextFormat(
                family,
                None,
                DWRITE_FONT_WEIGHT(font.weight as i32),
                DWRITE_FONT_STYLE_NORMAL,
                DWRITE_FONT_STRETCH_NORMAL,
                font.size,
                w!("en-us"),
            )?;
            f.SetTextAlignment(match align {
                Align::Leading => DWRITE_TEXT_ALIGNMENT_LEADING,
                Align::Center => DWRITE_TEXT_ALIGNMENT_CENTER,
                Align::Trailing => DWRITE_TEXT_ALIGNMENT_TRAILING,
            })?;
            if wrap {
                f.SetWordWrapping(DWRITE_WORD_WRAPPING_WRAP)?;
                f.SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_NEAR)?;
            } else {
                f.SetWordWrapping(DWRITE_WORD_WRAPPING_NO_WRAP)?;
                f.SetParagraphAlignment(DWRITE_PARAGRAPH_ALIGNMENT_CENTER)?;
                let sign = self.dwrite.CreateEllipsisTrimmingSign(&f)?;
                f.SetTrimming(
                    &DWRITE_TRIMMING {
                        granularity: DWRITE_TRIMMING_GRANULARITY_CHARACTER,
                        delimiter: 0,
                        delimiterCount: 0,
                    },
                    &sign,
                )?;
            }
            f
        };
        self.formats.borrow_mut().insert(key, f.clone());
        Ok(f)
    }

    fn metrics(&self, text: &str, font: Font, width: f32, wrap: bool) -> Option<DWRITE_TEXT_METRICS> {
        let f = self.format(font, Align::Leading, wrap).ok()?;
        let wide: Vec<u16> = text.encode_utf16().collect();
        // SAFETY: the layout lives for this call only.
        unsafe {
            let layout = self.dwrite.CreateTextLayout(&wide, &f, width, 10_000.0).ok()?;
            let mut m = DWRITE_TEXT_METRICS::default();
            layout.GetMetrics(&mut m).ok()?;
            Some(m)
        }
    }

    /// Drop outline as a path geometry.
    fn drop_geometry(&self, x: f32, y: f32, size: f32) -> windows::core::Result<ID2D1PathGeometry> {
        let d = drop_outline(x, y, size);
        // SAFETY: the sink is closed before the geometry is used.
        unsafe {
            let g = self.factory.CreatePathGeometry()?;
            let sink = g.Open()?;
            sink.BeginFigure(v(d.tip.0, d.tip.1), D2D1_FIGURE_BEGIN_FILLED);
            sink.AddLine(v(d.arc_start.0, d.arc_start.1));
            sink.AddArc(&D2D1_ARC_SEGMENT {
                point: v(d.arc_end.0, d.arc_end.1),
                size: D2D_SIZE_F {
                    width: d.radius,
                    height: d.radius,
                },
                rotationAngle: 0.0,
                sweepDirection: D2D1_SWEEP_DIRECTION_CLOCKWISE,
                arcSize: D2D1_ARC_SIZE_LARGE,
            });
            sink.EndFigure(D2D1_FIGURE_END_CLOSED);
            sink.Close()?;
            Ok(g)
        }
    }

    fn path(&self, points: &[(f32, f32)], closed: bool) -> windows::core::Result<ID2D1PathGeometry> {
        // SAFETY: as above.
        unsafe {
            let g = self.factory.CreatePathGeometry()?;
            let sink = g.Open()?;
            if let Some(first) = points.first() {
                sink.BeginFigure(v(first.0, first.1), D2D1_FIGURE_BEGIN_FILLED);
                for p in &points[1..] {
                    sink.AddLine(v(p.0, p.1));
                }
                sink.EndFigure(if closed {
                    D2D1_FIGURE_END_CLOSED
                } else {
                    windows::Win32::Graphics::Direct2D::Common::D2D1_FIGURE_END_OPEN
                });
            }
            sink.Close()?;
            Ok(g)
        }
    }

    /// Draw `scene` (DIPs) on `rt`, which is between BeginDraw and EndDraw.
    pub fn draw(&self, rt: &ID2D1RenderTarget, scene: &Scene, p: &Palette) -> windows::core::Result<()> {
        // SAFETY: drawing calls on a live render target; clip stack always balanced on return.
        let mut clip_depth = 0usize;
        unsafe {
            rt.SetAntialiasMode(D2D1_ANTIALIAS_MODE_PER_PRIMITIVE);
            rt.SetTextAntialiasMode(D2D1_TEXT_ANTIALIAS_MODE_GRAYSCALE);
            for op in &scene.ops {
                match op {
                    Op::Clip(Some(r)) => {
                        rt.PushAxisAlignedClip(&rectf(*r), D2D1_ANTIALIAS_MODE_ALIASED);
                        clip_depth += 1;
                    }
                    Op::Clip(None) => {
                        if clip_depth > 0 {
                            rt.PopAxisAlignedClip();
                            clip_depth -= 1;
                        }
                    }
                    _ => {
                        if let Err(e) = self.op(rt, op, p) {
                            while clip_depth > 0 {
                                rt.PopAxisAlignedClip();
                                clip_depth -= 1;
                            }
                            return Err(e);
                        }
                    }
                }
            }
            while clip_depth > 0 {
                rt.PopAxisAlignedClip();
                clip_depth -= 1;
            }
            Ok(())
        }
    }

    fn solid(&self, rt: &ID2D1RenderTarget, c: Rgba) -> windows::core::Result<ID2D1Brush> {
        // SAFETY: brush creation on a live target.
        unsafe { rt.CreateSolidColorBrush(&color(c), None)?.cast() }
    }

    fn gradient(
        &self,
        rt: &ID2D1RenderTarget,
        stops: &[(f32, Rgba)],
        from: Vector2,
        to: Vector2,
    ) -> windows::core::Result<ID2D1Brush> {
        let stops: Vec<D2D1_GRADIENT_STOP> = stops
            .iter()
            .map(|(position, c)| D2D1_GRADIENT_STOP {
                position: *position,
                color: color(*c),
            })
            .collect();
        // SAFETY: as above.
        unsafe {
            let coll = rt.CreateGradientStopCollection(&stops, D2D1_GAMMA_2_2, D2D1_EXTEND_MODE_CLAMP)?;
            rt.CreateLinearGradientBrush(
                &D2D1_LINEAR_GRADIENT_BRUSH_PROPERTIES {
                    startPoint: from,
                    endPoint: to,
                },
                None,
                &coll,
            )?
            .cast()
        }
    }

    fn radial_gradient(
        &self,
        rt: &ID2D1RenderTarget,
        stops: &[(f32, Rgba)],
        center: Vector2,
        origin_offset: Vector2,
        rx: f32,
        ry: f32,
    ) -> windows::core::Result<ID2D1Brush> {
        let stops: Vec<D2D1_GRADIENT_STOP> = stops
            .iter()
            .map(|(position, c)| D2D1_GRADIENT_STOP {
                position: *position,
                color: color(*c),
            })
            .collect();
        // SAFETY: brush creation on a live target.
        unsafe {
            let coll = rt.CreateGradientStopCollection(&stops, D2D1_GAMMA_2_2, D2D1_EXTEND_MODE_CLAMP)?;
            rt.CreateRadialGradientBrush(
                &D2D1_RADIAL_GRADIENT_BRUSH_PROPERTIES {
                    center,
                    gradientOriginOffset: origin_offset,
                    radiusX: rx.max(0.001),
                    radiusY: ry.max(0.001),
                },
                None,
                &coll,
            )?
            .cast()
        }
    }

    unsafe fn op(&self, rt: &ID2D1RenderTarget, op: &Op, p: &Palette) -> windows::core::Result<()> {
        // SAFETY (whole function): drawing on a live target with brushes made for it.
        unsafe {
            match op {
                Op::RoundRect {
                    rect,
                    radius,
                    fill,
                    stroke,
                } => {
                    let rr = D2D1_ROUNDED_RECT {
                        rect: rectf(*rect),
                        radiusX: *radius,
                        radiusY: *radius,
                    };
                    if let Some(f) = fill {
                        let b = match f {
                            Paint::Solid(c) => self.solid(rt, *c)?,
                            Paint::Vertical(top, bottom) => self.gradient(
                                rt,
                                &[(0.0, *top), (1.0, *bottom)],
                                v(rect.x, rect.y),
                                v(rect.x, rect.bottom()),
                            )?,
                            Paint::Stops(c) => self.gradient(
                                rt,
                                &[(0.0, c[0]), (1.0 / 3.0, c[1]), (2.0 / 3.0, c[2]), (1.0, c[3])],
                                v(rect.x, rect.y),
                                v(rect.x, rect.bottom()),
                            )?,
                        };
                        rt.FillRoundedRectangle(&rr, &b);
                    }
                    if let Some((c, w)) = stroke {
                        rt.DrawRoundedRectangle(&rr, &self.solid(rt, *c)?, *w, None);
                    }
                }
                Op::Ellipse {
                    cx,
                    cy,
                    rx,
                    ry,
                    fill,
                    stroke,
                } => {
                    let e = D2D1_ELLIPSE {
                        point: v(*cx, *cy),
                        radiusX: *rx,
                        radiusY: *ry,
                    };
                    if let Some(c) = fill {
                        rt.FillEllipse(&e, &self.solid(rt, *c)?);
                    }
                    if let Some((c, w)) = stroke {
                        rt.DrawEllipse(&e, &self.solid(rt, *c)?, *w, None);
                    }
                }
                Op::Line { from, to, color, width } => {
                    let style = (*width >= 1.5).then_some(&self.round);
                    rt.DrawLine(
                        v(from.0, from.1),
                        v(to.0, to.1),
                        &self.solid(rt, *color)?,
                        *width,
                        style,
                    );
                }
                Op::Text {
                    rect,
                    text,
                    font,
                    color,
                    align,
                    wrap,
                } => {
                    let f = self.format(*font, *align, *wrap)?;
                    let wide: Vec<u16> = tr(text).encode_utf16().collect();
                    rt.DrawText(
                        &wide,
                        &f,
                        &rectf(*rect),
                        &self.solid(rt, *color)?,
                        D2D1_DRAW_TEXT_OPTIONS_CLIP,
                        DWRITE_MEASURING_MODE_NATURAL,
                    );
                }
                Op::Glyph {
                    glyph,
                    cx,
                    cy,
                    size,
                    color,
                } => self.glyph(rt, *glyph, *cx, *cy, *size, *color)?,
                Op::Drop {
                    x,
                    y,
                    size,
                    state,
                    shimmer,
                } => self.drop(rt, *x, *y, *size, *state, *shimmer, p)?,
                Op::DropAura {
                    x,
                    y,
                    size,
                    color,
                    blur,
                    dy,
                } => self.drop_aura(rt, *x, *y, *size, *color, *blur, *dy)?,
                Op::Clip(Some(r)) => rt.PushAxisAlignedClip(&rectf(*r), D2D1_ANTIALIAS_MODE_ALIASED),
                Op::Clip(None) => rt.PopAxisAlignedClip(),
                Op::Shadow {
                    rect,
                    radius,
                    color,
                    blur,
                    dy,
                } => {
                    // Smooth quadratic-feathered layers: zero banding at the outer edge
                    // while compositing to the requested core opacity.
                    let opaque = Rgba { a: 1.0, ..*color };
                    for layer in shadow_layers(*blur, color.a) {
                        let grow = layer.grow;
                        let r = Rect::new(
                            rect.x - grow / 2.0,
                            rect.y + dy - grow / 2.0,
                            rect.w + grow,
                            rect.h + grow,
                        );
                        let rr = D2D1_ROUNDED_RECT {
                            rect: rectf(r),
                            radiusX: radius + grow / 2.0,
                            radiusY: radius + grow / 2.0,
                        };
                        rt.FillRoundedRectangle(&rr, &self.solid(rt, opaque.opacity(layer.alpha))?);
                    }
                }
            }
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    unsafe fn drop_aura(
        &self,
        rt: &ID2D1RenderTarget,
        x: f32,
        y: f32,
        size: f32,
        glow: Rgba,
        blur: f32,
        dy: f32,
    ) -> windows::core::Result<()> {
        let k = size / 28.0;
        let g: ID2D1Geometry = self.drop_geometry(x, y, size)?.cast()?;
        let base = Rgba { a: 1.0, ..glow };
        let a = glow.a.clamp(0.0, 1.0);
        let (gx, gy) = (x + 16.0 * k, y + 16.0 * k + dy);
        let r = (9.0 * k + blur * 1.45).max(1.0);
        let aura = self.radial_gradient(
            rt,
            &[
                (0.00, base.opacity(a * 0.82)),
                (0.32, base.opacity(a * 0.54)),
                (0.62, base.opacity(a * 0.20)),
                (0.84, base.opacity(a * 0.05)),
                (1.00, base.opacity(0.0)),
            ],
            v(gx, gy),
            v(0.0, 0.0),
            r,
            r,
        )?;
        // Pre-create 5 feathered teardrop contact-shadow passes (outermost -> innermost).
        // Scaling & filling the exact Drop geometry avoids stroke-over-fill overlap seams
        // and casts a genuine silhouette shadow from both the sharp tip and circular belly.
        let shadow_passes: [(f32, f32, f32, f32); 5] = [
            (1.20, 0.45 * k, 2.55 * k, 0.008),
            (1.15, 0.36 * k, 2.05 * k, 0.022),
            (1.10, 0.27 * k, 1.55 * k, 0.044),
            (1.05, 0.18 * k, 1.10 * k, 0.075),
            (1.01, 0.09 * k, 0.72 * k, 0.115),
        ];
        let mut shadow_brushes = Vec::with_capacity(shadow_passes.len());
        for (_, _, _, alpha) in shadow_passes {
            shadow_brushes.push(self.solid(rt, Rgba::BLACK.opacity(alpha))?);
        }
        let (pivot_x, pivot_y) = (x + 15.0 * k, y + 15.0 * k);
        // SAFETY: drawing on a live target; transform is always reset to identity.
        unsafe {
            rt.FillEllipse(
                &D2D1_ELLIPSE {
                    point: v(gx, gy),
                    radiusX: r,
                    radiusY: r,
                },
                &aura,
            );
            for ((sc, dx, sdy, _), brush) in shadow_passes.iter().zip(shadow_brushes.iter()) {
                rt.SetTransform(&Matrix3x2 {
                    M11: *sc,
                    M12: 0.0,
                    M21: 0.0,
                    M22: *sc,
                    M31: pivot_x * (1.0 - *sc) + *dx,
                    M32: pivot_y * (1.0 - *sc) + *sdy,
                });
                rt.FillGeometry(&g, brush, None);
            }
            rt.SetTransform(&Matrix3x2::identity());
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    unsafe fn drop(
        &self,
        rt: &ID2D1RenderTarget,
        x: f32,
        y: f32,
        size: f32,
        state: BuddyState,
        shimmer: Option<f32>,
        p: &Palette,
    ) -> windows::core::Result<()> {
        let k = size / 28.0;
        let g: ID2D1Geometry = self.drop_geometry(x, y, size)?.cast()?;
        let body = drop_body_stops(state, p);
        let bounce_col = mix_rgba(body[0], Rgba::WHITE, 0.35);
        // SAFETY: drawing on a live target.
        unsafe {
            // 1. Subtle outer contrast contour behind the white rim so the Drop stays
            //    razor-crisp over pure white windows as well as dark backgrounds.
            if size >= 22.0 {
                let outer_soft = self.solid(rt, Rgba::BLACK.opacity(0.09))?;
                rt.DrawGeometry(&g, &outer_soft, 3.35 * k, &self.round);
            }
            let outer_crisp = self.solid(rt, Rgba::BLACK.opacity(if size < 20.0 { 0.24 } else { 0.30 }))?;
            rt.DrawGeometry(&g, &outer_crisp, 2.55 * k, &self.round);

            // 2. Rich diagonal base gradient spanning the actual Drop bounds (3..25).
            let fill = self.gradient(
                rt,
                &[(0.0, body[0]), (0.48, body[1]), (1.0, body[2])],
                v(x + 4.0 * k, y + 4.0 * k),
                v(x + 24.5 * k, y + 24.5 * k),
            )?;
            rt.FillGeometry(&g, &fill, None);

            // 3. Off-center 3D radial dome shading (upper-left key light -> deep bottom-right).
            let dome = self.radial_gradient(
                rt,
                &[
                    (0.00, Rgba::WHITE.opacity(0.24)),
                    (0.40, Rgba::WHITE.opacity(0.05)),
                    (0.70, Rgba::BLACK.opacity(0.0)),
                    (1.00, Rgba::BLACK.opacity(0.22)),
                ],
                v(x + 14.2 * k, y + 14.2 * k),
                v(-3.8 * k, -3.8 * k),
                12.2 * k,
                12.2 * k,
            )?;
            rt.FillGeometry(&g, &dome, None);

            // 4. Warm subsurface bounce glow along the lower-right inner edge.
            let bounce = self.radial_gradient(
                rt,
                &[
                    (0.00, bounce_col.opacity(0.32)),
                    (0.55, bounce_col.opacity(0.09)),
                    (1.00, bounce_col.opacity(0.0)),
                ],
                v(x + 21.2 * k, y + 21.2 * k),
                v(0.0, 0.0),
                7.6 * k,
                7.6 * k,
            )?;
            rt.FillGeometry(&g, &bounce, None);

            // 5. Silky 5-stop iridescent sweep while Thinking, clipped cleanly inside `&g`.
            if let Some(phase) = shimmer {
                let bx = x + (-24.0 + 48.0 * phase + 14.0) * k;
                let band = self.gradient(
                    rt,
                    &[
                        (0.00, Rgba::WHITE.opacity(0.0)),
                        (0.28, p.sky.opacity(0.24)),
                        (0.50, Rgba::WHITE.opacity(0.84)),
                        (0.72, p.sky.opacity(0.46)),
                        (1.00, p.sky.opacity(0.0)),
                    ],
                    v(bx - 8.5 * k, y + 2.5 * k),
                    v(bx + 8.5 * k, y + 11.0 * k),
                )?;
                rt.FillGeometry(&g, &band, None);
            }

            // 6. Feathered curved specular glass sheen + upper-neck micro-glint,
            //    clipped cleanly inside `&g` via brush transform (zero hard oval edge).
            let (hx, hy) = (x + 12.1 * k, y + 12.1 * k);
            let spec = self.radial_gradient(
                rt,
                &[
                    (0.00, Rgba::WHITE.opacity(0.60)),
                    (0.36, Rgba::WHITE.opacity(0.30)),
                    (0.72, Rgba::WHITE.opacity(0.07)),
                    (1.00, Rgba::WHITE.opacity(0.0)),
                ],
                v(hx, hy),
                v(-0.8 * k, -0.4 * k),
                5.4 * k,
                3.1 * k,
            )?;
            spec.SetTransform(&Matrix3x2::rotation_around(-42.0, v(hx, hy)));
            rt.FillGeometry(&g, &spec, None);

            if size >= 20.0 {
                let (gx, gy) = (x + 8.9 * k, y + 8.9 * k);
                let glint = self.radial_gradient(
                    rt,
                    &[
                        (0.00, Rgba::WHITE.opacity(0.72)),
                        (0.45, Rgba::WHITE.opacity(0.20)),
                        (1.00, Rgba::WHITE.opacity(0.0)),
                    ],
                    v(gx, gy),
                    v(0.0, 0.0),
                    2.1 * k,
                    1.25 * k,
                )?;
                glint.SetTransform(&Matrix3x2::rotation_around(-42.0, v(gx, gy)));
                rt.FillGeometry(&g, &glint, None);
            }

            // 7. Pearlescent crisp white outer rim with smooth round hotspot tip.
            let rim = self.gradient(
                rt,
                &[
                    (0.00, Rgba::WHITE),
                    (0.55, Rgba::WHITE.opacity(0.96)),
                    (1.00, hex(0xEDF0F5, 0.93)),
                ],
                v(x + 3.0 * k, y + 3.0 * k),
                v(x + 25.0 * k, y + 25.0 * k),
            )?;
            rt.DrawGeometry(&g, &rim, 1.55 * k, &self.round);

            // 8. State glyph with subtle drop shadow for crisp contrast.
            let (cx, cy) = (x + 16.0 * k, y + 16.0 * k);
            let inner = match state {
                BuddyState::Paused | BuddyState::Waiting => Some((Glyph::Pause, 7.0 * k)),
                BuddyState::Error => Some((Glyph::Exclaim, 10.0 * k)),
                BuddyState::Done => Some((Glyph::Check, 7.5 * k)),
                _ => None,
            };
            if let Some((glyph, gs)) = inner {
                self.glyph(rt, glyph, cx, cy + 0.70 * k, gs, Rgba::BLACK.opacity(0.28))?;
                self.glyph(rt, glyph, cx, cy, gs, Rgba::WHITE)?;
            }
        }
        Ok(())
    }

    unsafe fn glyph(
        &self,
        rt: &ID2D1RenderTarget,
        glyph: Glyph,
        cx: f32,
        cy: f32,
        s: f32,
        c: Rgba,
    ) -> windows::core::Result<()> {
        let b = self.solid(rt, c)?;
        let line = |x0: f32, y0: f32, x1: f32, y1: f32, w: f32| {
            // SAFETY: drawing on a live target.
            unsafe {
                rt.DrawLine(
                    v(cx + x0 * s, cy + y0 * s),
                    v(cx + x1 * s, cy + y1 * s),
                    &b,
                    w * s,
                    &self.round,
                )
            }
        };
        // SAFETY: drawing on a live target.
        unsafe {
            match glyph {
                Glyph::Gear => {
                    for i in 0..8 {
                        let a = i as f32 * std::f32::consts::PI / 4.0;
                        line(0.30 * a.cos(), 0.30 * a.sin(), 0.46 * a.cos(), 0.46 * a.sin(), 0.16);
                    }
                    let ring = D2D1_ELLIPSE {
                        point: v(cx, cy),
                        radiusX: 0.30 * s,
                        radiusY: 0.30 * s,
                    };
                    rt.DrawEllipse(&ring, &b, 0.11 * s, None);
                    let hole = D2D1_ELLIPSE {
                        point: v(cx, cy),
                        radiusX: 0.11 * s,
                        radiusY: 0.11 * s,
                    };
                    rt.DrawEllipse(&hole, &b, 0.09 * s, None);
                }
                Glyph::Mic => {
                    let head = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.22 * s, cy - 0.55 * s, 0.44 * s, 0.68 * s)),
                        radiusX: 0.22 * s,
                        radiusY: 0.22 * s,
                    };
                    rt.FillRoundedRectangle(&head, &b);
                    let cup: Vec<(f32, f32)> = (0..=8)
                        .map(|i| {
                            let a = std::f32::consts::PI * i as f32 / 8.0;
                            (cx + 0.38 * s * a.cos(), cy - 0.05 * s + 0.38 * s * a.sin())
                        })
                        .collect();
                    let g = self.path(&cup, false)?;
                    rt.DrawGeometry(&g, &b, 0.11 * s, &self.round);
                    line(0.0, 0.33, 0.0, 0.52, 0.11);
                }
                Glyph::Check => {
                    let g = self.path(
                        &[
                            (cx - 0.42 * s, cy + 0.02 * s),
                            (cx - 0.12 * s, cy + 0.32 * s),
                            (cx + 0.45 * s, cy - 0.35 * s),
                        ],
                        false,
                    )?;
                    rt.DrawGeometry(&g, &b, 0.24 * s, &self.round);
                }
                Glyph::Cross => {
                    line(-0.36, -0.36, 0.36, 0.36, 0.24);
                    line(-0.36, 0.36, 0.36, -0.36, 0.24);
                }
                Glyph::Warning => {
                    let g = self.path(
                        &[
                            (cx, cy - 0.5 * s),
                            (cx + 0.55 * s, cy + 0.45 * s),
                            (cx - 0.55 * s, cy + 0.45 * s),
                        ],
                        true,
                    )?;
                    rt.FillGeometry(&g, &b, None);
                    rt.DrawGeometry(&g, &b, 0.12 * s, &self.round);
                    let white = self.solid(rt, Rgba::WHITE)?;
                    rt.DrawLine(
                        v(cx, cy - 0.15 * s),
                        v(cx, cy + 0.12 * s),
                        &white,
                        0.12 * s,
                        &self.round,
                    );
                    let dot = D2D1_ELLIPSE {
                        point: v(cx, cy + 0.3 * s),
                        radiusX: 0.06 * s,
                        radiusY: 0.06 * s,
                    };
                    rt.FillEllipse(&dot, &white);
                }
                Glyph::Square => {
                    let r = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - s / 2.0, cy - s / 2.0, s, s)),
                        radiusX: 1.5,
                        radiusY: 1.5,
                    };
                    rt.FillRoundedRectangle(&r, &b);
                }
                Glyph::Pause => {
                    let cr = (0.13 * s).max(0.6);
                    for dx in [-0.31, 0.31] {
                        let r = D2D1_ROUNDED_RECT {
                            rect: rectf(Rect::new(cx + dx * s - 0.157 * s, cy - s / 2.0, 0.314 * s, s)),
                            radiusX: cr,
                            radiusY: cr,
                        };
                        rt.FillRoundedRectangle(&r, &b);
                    }
                }
                Glyph::Exclaim => {
                    line(0.0, -0.4, 0.0, 0.12, 0.22);
                    let dot = D2D1_ELLIPSE {
                        point: v(cx, cy + 0.38 * s),
                        radiusX: 0.12 * s,
                        radiusY: 0.12 * s,
                    };
                    rt.FillEllipse(&dot, &b);
                }
                Glyph::Keyboard => {
                    let r = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.55 * s, cy - 0.35 * s, 1.1 * s, 0.7 * s)),
                        radiusX: 0.12 * s,
                        radiusY: 0.12 * s,
                    };
                    rt.DrawRoundedRectangle(&r, &b, 0.1 * s, None);
                    line(-0.25, 0.12, 0.25, 0.12, 0.1);
                    for dx in [-0.3, 0.0, 0.3] {
                        line(dx, -0.12, dx + 0.01, -0.12, 0.12);
                    }
                }
                Glyph::Play => {
                    let g = self.path(
                        &[
                            (cx - 0.35 * s, cy - 0.45 * s),
                            (cx + 0.45 * s, cy),
                            (cx - 0.35 * s, cy + 0.45 * s),
                        ],
                        true,
                    )?;
                    rt.FillGeometry(&g, &b, None);
                }
                Glyph::ChevronLeft => {
                    let g = self.path(
                        &[
                            (cx + 0.2 * s, cy - 0.45 * s),
                            (cx - 0.25 * s, cy),
                            (cx + 0.2 * s, cy + 0.45 * s),
                        ],
                        false,
                    )?;
                    rt.DrawGeometry(&g, &b, 0.16 * s, &self.round);
                }
                Glyph::Updown => {
                    for sign in [-1.0f32, 1.0] {
                        let g = self.path(
                            &[
                                (cx - 0.3 * s, cy + sign * 0.15 * s),
                                (cx, cy + sign * 0.45 * s),
                                (cx + 0.3 * s, cy + sign * 0.15 * s),
                            ],
                            false,
                        )?;
                        rt.DrawGeometry(&g, &b, 0.14 * s, &self.round);
                    }
                }
                Glyph::Hand => {
                    let palm = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.32 * s, cy - 0.1 * s, 0.64 * s, 0.6 * s)),
                        radiusX: 0.2 * s,
                        radiusY: 0.2 * s,
                    };
                    rt.FillRoundedRectangle(&palm, &b);
                    for (dx, top) in [(-0.26, 0.38), (-0.09, 0.5), (0.08, 0.48), (0.25, 0.36)] {
                        line(dx, -top, dx, 0.0, 0.15);
                    }
                    line(-0.32, 0.18, -0.48, 0.0, 0.14);
                }
                Glyph::Screen => {
                    let r = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.55 * s, cy - 0.42 * s, 1.1 * s, 0.68 * s)),
                        radiusX: 0.1 * s,
                        radiusY: 0.1 * s,
                    };
                    rt.DrawRoundedRectangle(&r, &b, 0.11 * s, None);
                    line(0.0, 0.26, 0.0, 0.42, 0.11);
                    line(-0.24, 0.44, 0.24, 0.44, 0.11);
                }
                Glyph::Chat => {
                    let r = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.5 * s, cy - 0.42 * s, 1.0 * s, 0.72 * s)),
                        radiusX: 0.18 * s,
                        radiusY: 0.18 * s,
                    };
                    rt.FillRoundedRectangle(&r, &b);
                    let tail = self.path(
                        &[
                            (cx - 0.28 * s, cy + 0.26 * s),
                            (cx - 0.42 * s, cy + 0.50 * s),
                            (cx - 0.04 * s, cy + 0.26 * s),
                        ],
                        true,
                    )?;
                    rt.FillGeometry(&tail, &b, None);
                }
                Glyph::Key => {
                    let head = D2D1_ELLIPSE {
                        point: v(cx - 0.22 * s, cy - 0.05 * s),
                        radiusX: 0.24 * s,
                        radiusY: 0.24 * s,
                    };
                    rt.DrawEllipse(&head, &b, 0.13 * s, None);
                    line(0.02, -0.05, 0.50, -0.05, 0.13);
                    line(0.32, -0.05, 0.32, 0.18, 0.12);
                    line(0.48, -0.05, 0.48, 0.14, 0.12);
                }
                Glyph::Grid => {
                    for dx in [-0.42f32, 0.08] {
                        for dy in [-0.42f32, 0.08] {
                            let r = D2D1_ROUNDED_RECT {
                                rect: rectf(Rect::new(cx + dx * s, cy + dy * s, 0.34 * s, 0.34 * s)),
                                radiusX: 0.07 * s,
                                radiusY: 0.07 * s,
                            };
                            rt.FillRoundedRectangle(&r, &b);
                        }
                    }
                }
                Glyph::Building => {
                    let r = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.38 * s, cy - 0.48 * s, 0.76 * s, 0.96 * s)),
                        radiusX: 0.08 * s,
                        radiusY: 0.08 * s,
                    };
                    rt.DrawRoundedRectangle(&r, &b, 0.10 * s, None);
                    for wy in [-0.28f32, -0.04, 0.20] {
                        for wx in [-0.18f32, 0.06] {
                            let w = D2D1_ROUNDED_RECT {
                                rect: rectf(Rect::new(cx + wx * s, cy + wy * s, 0.12 * s, 0.12 * s)),
                                radiusX: 0.02 * s,
                                radiusY: 0.02 * s,
                            };
                            rt.FillRoundedRectangle(&w, &b);
                        }
                    }
                }
                Glyph::Sparkle => {
                    let star = self.path(
                        &[
                            (cx, cy - 0.52 * s),
                            (cx + 0.14 * s, cy - 0.14 * s),
                            (cx + 0.52 * s, cy),
                            (cx + 0.14 * s, cy + 0.14 * s),
                            (cx, cy + 0.52 * s),
                            (cx - 0.14 * s, cy + 0.14 * s),
                            (cx - 0.52 * s, cy),
                            (cx - 0.14 * s, cy - 0.14 * s),
                        ],
                        true,
                    )?;
                    rt.FillGeometry(&star, &b, None);
                }
                Glyph::Speaker => {
                    let body = self.path(
                        &[
                            (cx - 0.46 * s, cy - 0.18 * s),
                            (cx - 0.20 * s, cy - 0.18 * s),
                            (cx + 0.08 * s, cy - 0.42 * s),
                            (cx + 0.08 * s, cy + 0.42 * s),
                            (cx - 0.20 * s, cy + 0.18 * s),
                            (cx - 0.46 * s, cy + 0.18 * s),
                        ],
                        true,
                    )?;
                    rt.FillGeometry(&body, &b, None);
                    for r in [0.24f32, 0.40] {
                        let pts: Vec<(f32, f32)> = (-3..=3)
                            .map(|k| {
                                let a = k as f32 * 0.24;
                                (cx + 0.12 * s + r * s * a.cos(), cy + r * s * a.sin())
                            })
                            .collect();
                        let g = self.path(&pts, false)?;
                        rt.DrawGeometry(&g, &b, 0.10 * s, &self.round);
                    }
                }
                Glyph::Shield => {
                    let g = self.path(
                        &[
                            (cx, cy - 0.50 * s),
                            (cx + 0.44 * s, cy - 0.30 * s),
                            (cx + 0.36 * s, cy + 0.18 * s),
                            (cx, cy + 0.52 * s),
                            (cx - 0.36 * s, cy + 0.18 * s),
                            (cx - 0.44 * s, cy - 0.30 * s),
                        ],
                        true,
                    )?;
                    rt.FillGeometry(&g, &b, None);
                }
                Glyph::Lock => {
                    let body = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.38 * s, cy - 0.06 * s, 0.76 * s, 0.54 * s)),
                        radiusX: 0.12 * s,
                        radiusY: 0.12 * s,
                    };
                    rt.FillRoundedRectangle(&body, &b);
                    let shackle: Vec<(f32, f32)> = (0..=8)
                        .map(|i| {
                            let a = std::f32::consts::PI * (1.0 + i as f32 / 8.0);
                            (cx + 0.24 * s * a.cos(), cy - 0.08 * s + 0.32 * s * a.sin())
                        })
                        .collect();
                    let g = self.path(&shackle, false)?;
                    rt.DrawGeometry(&g, &b, 0.12 * s, &self.round);
                }
                Glyph::Cpu => {
                    let r = D2D1_ROUNDED_RECT {
                        rect: rectf(Rect::new(cx - 0.32 * s, cy - 0.32 * s, 0.64 * s, 0.64 * s)),
                        radiusX: 0.10 * s,
                        radiusY: 0.10 * s,
                    };
                    rt.DrawRoundedRectangle(&r, &b, 0.11 * s, None);
                    for d in [-0.14f32, 0.14] {
                        line(d, -0.32, d, -0.50, 0.10);
                        line(d, 0.32, d, 0.50, 0.10);
                        line(-0.32, d, -0.50, d, 0.10);
                        line(0.32, d, 0.50, d, 0.10);
                    }
                }
                Glyph::ArrowDown => {
                    line(0.0, -0.42, 0.0, 0.34, 0.14);
                    let head = self.path(
                        &[
                            (cx - 0.28 * s, cy + 0.08 * s),
                            (cx, cy + 0.38 * s),
                            (cx + 0.28 * s, cy + 0.08 * s),
                        ],
                        false,
                    )?;
                    rt.DrawGeometry(&head, &b, 0.14 * s, &self.round);
                }
                Glyph::DashedCircle => {
                    let segs = 10;
                    for i in 0..segs {
                        let a0 = (i as f32 / segs as f32) * std::f32::consts::TAU;
                        let a1 = ((i as f32 + 0.55) / segs as f32) * std::f32::consts::TAU;
                        let r = 0.42 * s;
                        rt.DrawLine(
                            v(cx + r * a0.cos(), cy + r * a0.sin()),
                            v(cx + r * a1.cos(), cy + r * a1.sin()),
                            &b,
                            0.12 * s,
                            &self.round,
                        );
                    }
                }
            }
        }
        Ok(())
    }
}

impl Measure for Renderer {
    fn width(&self, text: &str, font: Font) -> f32 {
        let text = &tr(text);
        self.metrics(text, font, 10_000.0, false)
            .map(|m| m.widthIncludingTrailingWhitespace)
            .unwrap_or_else(|| crate::ui::draw::Estimate.width(text, font))
    }

    fn height(&self, text: &str, font: Font, width: f32) -> f32 {
        let text = &tr(text);
        self.metrics(text, font, width, true)
            .map(|m| m.height)
            .unwrap_or_else(|| crate::ui::draw::Estimate.height(text, font, width))
    }
}

pub fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}
