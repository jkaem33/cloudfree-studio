/**
 * Colour adjustments of the image editor and the timeline, computed per pixel.
 *
 * `CanvasRenderingContext2D.filter` does not exist in WebKit, so in the Mac app every value set
 * there was ignored. The matrices below are the ones of the CSS filter functions, so pictures look
 * the same in every browser, in the preview and in the export.
 */

/** Three rows of red, green, blue and a constant; values from 0 to 1. */
export type Matrix = readonly number[]

const diagonal = (slope: number, offset: number): Matrix =>
  [slope, 0, 0, offset, 0, slope, 0, offset, 0, 0, slope, offset]
/** From the full effect (3 × 3) at amount 1 to the unchanged colour at 0. */
const blend = (full: number[], amount: number): Matrix =>
  [0, 1, 2].flatMap(row => [...[0, 1, 2].map(i => (row === i ? 1 - amount : 0) + full[row * 3 + i] * amount), 0])

const GRAY = [.2126, .7152, .0722, .2126, .7152, .0722, .2126, .7152, .0722]
const SEPIA = [.393, .769, .189, .349, .686, .168, .272, .534, .131]
const LUMA = [.213, .715, .072, .213, .715, .072, .213, .715, .072]

const FUNCTIONS: Record<string, (value: number) => Matrix> = {
  brightness: v => diagonal(v, 0),
  contrast: v => diagonal(v, .5 - v / 2),
  saturate: v => blend(LUMA, 1 - v),
  grayscale: v => blend(GRAY, v),
  sepia: v => blend(SEPIA, v),
  'hue-rotate': degrees => {
    const c = Math.cos(degrees * Math.PI / 180), s = Math.sin(degrees * Math.PI / 180)
    return [
      .213 + .787 * c - .213 * s, .715 - .715 * c - .715 * s, .072 - .072 * c + .928 * s, 0,
      .213 - .213 * c + .143 * s, .715 + .285 * c + .14 * s, .072 - .072 * c - .283 * s, 0,
      .213 - .213 * c - .787 * s, .715 - .715 * c + .715 * s, .072 + .928 * c + .072 * s, 0,
    ]
  },
}

/** 'contrast(1.15) saturate(1.25)' as matrices, in the order in which they apply. */
export function matrices(filter: string): Matrix[] {
  return Array.from(filter.matchAll(/([a-z-]+)\(([\d.]+)(?:deg)?\)/g), ([, name, value]) => FUNCTIONS[name](+value))
}

const limit = (x: number) => Math.min(1, Math.max(0, x))
/** One colour (0 to 1) through all steps. Each step is limited to the visible range, as in CSS. */
export function recolor(steps: Matrix[], color: readonly number[]) {
  return steps.reduce<readonly number[]>((c, m) =>
    [0, 4, 8].map(row => limit(m[row] * c[0] + m[row + 1] * c[1] + m[row + 2] * c[2] + m[row + 3])), color)
}

/** Changes RGBA bytes in place. */
export function applyLook(data: Uint8ClampedArray, steps: Matrix[]) {
  for (let i = 0; i < data.length; i += 4) {
    let r = data[i] / 255, g = data[i + 1] / 255, b = data[i + 2] / 255
    for (const m of steps) {
      const x = limit(m[0] * r + m[1] * g + m[2] * b + m[3])
      const y = limit(m[4] * r + m[5] * g + m[6] * b + m[7])
      b = limit(m[8] * r + m[9] * g + m[10] * b + m[11])
      r = x
      g = y
    }
    data[i] = r * 255
    data[i + 1] = g * 255
    data[i + 2] = b * 255
  }
}

const MAX_STEPS = 8
const VERTEX = `#version 300 es
out vec2 at;
void main() {
  at = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.;
  gl_Position = vec4(at.x * 2. - 1., 1. - at.y * 2., 0, 1);
}`
const FRAGMENT = `#version 300 es
precision highp float;
in vec2 at;
out vec4 color;
uniform sampler2D picture;
uniform int count;
uniform vec4 rows[${MAX_STEPS * 3}];
void main() {
  vec3 c = texture(picture, at).rgb;
  for (int i = 0; i < count; i++) {
    vec4 v = vec4(c, 1);
    c = clamp(vec3(dot(rows[i * 3], v), dot(rows[i * 3 + 1], v), dot(rows[i * 3 + 2], v)), 0., 1.);
  }
  color = vec4(c, 1);
}`

function graphics() {
  const canvas = document.createElement('canvas')
  const gl = canvas.getContext('webgl2', { alpha: false, antialias: false, depth: false })
  const program = gl?.createProgram()
  if (!gl || !program) return null
  for (const [type, code] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]] as const) {
    const shader = gl.createShader(type)!
    gl.shaderSource(shader, code)
    gl.compileShader(shader)
    gl.attachShader(program, shader)
  }
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null
  gl.useProgram(program)
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture())
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
  return { canvas, gl, count: gl.getUniformLocation(program, 'count'), rows: gl.getUniformLocation(program, 'rows') }
}

/**
 * Colours moving pictures. A film is recorded in real time, so this runs on the graphics chip and
 * only without WebGL 2 on the processor. The returned canvas is valid until the next call.
 */
export function lookPainter(gpu = true) {
  const plain = document.createElement('canvas')
  let chip: ReturnType<typeof graphics> | undefined = gpu ? undefined : null
  return {
    paint(source: CanvasImageSource, width: number, height: number, filter: string): HTMLCanvasElement {
      const steps = matrices(filter)
      plain.width = Math.max(1, Math.round(width))
      plain.height = Math.max(1, Math.round(height))
      const context = plain.getContext('2d', { willReadFrequently: chip === null })!
      context.drawImage(source, 0, 0, plain.width, plain.height)
      if (!steps.length) return plain
      if (chip === undefined) chip = graphics()
      if (chip && !chip.gl.isContextLost()) {
        const { canvas, gl, count, rows } = chip
        canvas.width = plain.width
        canvas.height = plain.height
        gl.viewport(0, 0, canvas.width, canvas.height)
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, plain)
        gl.uniform1i(count, steps.length)
        gl.uniform4fv(rows, steps.flat())
        gl.drawArrays(gl.TRIANGLES, 0, 3)
        return canvas
      }
      const image = context.getImageData(0, 0, plain.width, plain.height)
      applyLook(image.data, steps)
      context.putImageData(image, 0, 0)
      return plain
    },
    /** Browsers allow only a few graphics contexts at a time. */
    close() {
      chip?.gl.getExtension('WEBGL_lose_context')?.loseContext()
      chip = null
    },
  }
}
