import shaderSource from "./blackhole.wgsl?raw";
import { DiskGas, HoleSky, UNIFORM_BYTES, packUniforms } from "./world";
import type { BlackHoleUniforms } from "./world";
import { HoleSwarm, SWARM_BYTES } from "./swarm";

interface SharedGPU {
  device: GPUDevice;
  format: GPUTextureFormat;
  pipeline: GPURenderPipeline;
  gas: GPUTexture;
}

let sharedGPU: Promise<SharedGPU> | undefined;

async function createSharedGPU(): Promise<SharedGPU> {
  if (!navigator.gpu) {
    throw new Error("WebGPU is unavailable in this WebView.");
  }

  const isWindows =
    typeof navigator !== "undefined" && /Windows/i.test(navigator.userAgent);
  const adapter = isWindows
    ? await navigator.gpu.requestAdapter()
    : ((await navigator.gpu.requestAdapter({ powerPreference: "low-power" })) ??
      (await navigator.gpu.requestAdapter()));

  if (!adapter) {
    throw new Error("No WebGPU adapter was found.");
  }

  const device = await adapter.requestDevice();
  const format = navigator.gpu.getPreferredCanvasFormat();

  const module = device.createShaderModule({
    label: "Hypergravity Schwarzschild shader",
    code: shaderSource,
  });

  const compilation = await module.getCompilationInfo();
  const errors = compilation.messages.filter((message) => message.type === "error");

  if (errors.length > 0) {
    throw new Error(
      errors
        .map((message) => `${message.lineNum}:${message.linePos} ${message.message}`)
        .join("\n")
    );
  }

  const pipeline = await device.createRenderPipelineAsync({
    label: "Hypergravity black hole",
    layout: "auto",
    vertex: {
      module,
      entryPoint: "vsMain",
    },
    fragment: {
      module,
      entryPoint: "fsMain",
      targets: [{ format }],
    },
    primitive: {
      topology: "triangle-list",
      cullMode: "none",
    },
  });

  const gas = device.createTexture({
    label: "DiskGas 128x256 RGBA8UINT",
    size: {
      width: DiskGas.around,
      height: DiskGas.across,
      depthOrArrayLayers: 1,
    },
    format: "rgba8uint",
    usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST,
  });

  device.queue.writeTexture(
    { texture: gas },
    DiskGas.table(),
    {
      bytesPerRow: DiskGas.around * 4,
      rowsPerImage: DiskGas.across,
    },
    {
      width: DiskGas.around,
      height: DiskGas.across,
      depthOrArrayLayers: 1,
    }
  );

  void device.lost.then((info) => {
    sharedGPU = undefined;
    if (info.reason !== "destroyed") {
      console.error("Hypergravity GPU device lost", info.message);
    }
  });

  return {
    device,
    format,
    pipeline,
    gas,
  };
}

function getSharedGPU(): Promise<SharedGPU> {
  if (!sharedGPU) {
    sharedGPU = createSharedGPU().catch((error) => {
      sharedGPU = undefined;
      throw error;
    });
  }
  return sharedGPU;
}

export class BlackHoleRenderer {
  private readonly canvas: HTMLCanvasElement;
  private readonly gpu: SharedGPU;
  private readonly context: GPUCanvasContext;

  private readonly uniformBuffer: GPUBuffer;
  private readonly swarmBuffer: GPUBuffer;
  private readonly bindGroup: GPUBindGroup;

  private readonly uniformFloats = new Float32Array(UNIFORM_BYTES / 4);
  private readonly swarmBytes = new ArrayBuffer(SWARM_BYTES);

  private destroyed = false;

  /** Nothing comes once the canvas has gone, since two renderers would take its context from each other. */
  static async create(canvas: HTMLCanvasElement, isWanted: () => boolean): Promise<BlackHoleRenderer | undefined> {
    const gpu = await getSharedGPU();
    return isWanted() ? new BlackHoleRenderer(canvas, gpu) : undefined;
  }

  private constructor(canvas: HTMLCanvasElement, gpu: SharedGPU) {
    this.canvas = canvas;
    this.gpu = gpu;

    const context = canvas.getContext("webgpu");
    if (!context) {
      throw new Error("Could not create WebGPU canvas context.");
    }
    this.context = context;

    const { device, pipeline, gas, format } = gpu;

    context.configure({
      device,
      format,
      alphaMode: "premultiplied",
      colorSpace: "srgb",
    });

    this.uniformBuffer = device.createBuffer({
      label: "BlackHoleUniforms",
      size: UNIFORM_BYTES,
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
    });

    this.swarmBuffer = device.createBuffer({
      label: "HoleSwarm tiles and pieces",
      size: SWARM_BYTES,
      usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST,
    });

    this.bindGroup = device.createBindGroup({
      layout: pipeline.getBindGroupLayout(0),
      entries: [
        {
          binding: 0,
          resource: { buffer: this.uniformBuffer },
        },
        {
          binding: 1,
          resource: gas.createView(),
        },
        {
          binding: 2,
          resource: { buffer: this.swarmBuffer },
        },
      ],
    });
  }

  render(uniforms: BlackHoleUniforms): void {
    if (this.destroyed) return;

    const { device, pipeline } = this.gpu;
    const scale = Math.max(1, uniforms.quality[3]);
    const width = uniforms.bounds[2];
    const height = uniforms.bounds[3];

    const pixelWidth = Math.max(1, Math.round(width * scale));
    const pixelHeight = Math.max(1, Math.round(height * scale));

    if (this.canvas.width !== pixelWidth || this.canvas.height !== pixelHeight) {
      this.canvas.width = pixelWidth;
      this.canvas.height = pixelHeight;
    }

    device.queue.writeBuffer(this.uniformBuffer, 0, packUniforms(uniforms, this.uniformFloats));

    if (uniforms.sky[0] > 0) {
      const size = width / HoleSky.width;
      const extent = uniforms.camera[3];
      const point = (extent / (size / 2)) * (size < 200 ? 0.8 : 1);

      const pieces = HoleSwarm.pieces(
        Math.fround(uniforms.plasma[0]),
        uniforms.camera,
        HoleSwarm.count(size),
        point,
        Math.fround(uniforms.plasma[1])
      );

      HoleSwarm.data(pieces, [extent * HoleSky.width, extent * HoleSky.height], this.swarmBytes);
      device.queue.writeBuffer(this.swarmBuffer, 0, this.swarmBytes);
    }

    const encoder = device.createCommandEncoder({
      label: "Hypergravity black hole frame",
    });

    const pass = encoder.beginRenderPass({
      colorAttachments: [
        {
          view: this.context.getCurrentTexture().createView(),
          loadOp: "clear",
          storeOp: "store",
          clearValue: { r: 0, g: 0, b: 0, a: 0 },
        },
      ],
    });

    pass.setPipeline(pipeline);
    pass.setBindGroup(0, this.bindGroup);
    pass.draw(3);
    pass.end();

    device.queue.submit([encoder.finish()]);
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    this.uniformBuffer.destroy();
    this.swarmBuffer.destroy();
    this.context.unconfigure();
  }
}
