# Attribution

This project includes `2x_pulse_fast.onnx` from [Phips/PULSE](https://huggingface.co/Phips/PULSE).
The PULSE source code and released pretrained weights are MIT-licensed. The model
was trained on CC0/public-domain images, according to its upstream model card.

PULSE uses a fixed **Magic Kernel Sharp 2013 (MKS2013)** base upsampler:

- Algorithm and original reference: **John Costella**, *Magic Kernel Sharp*,
  https://johncostella.com/magic/
- Public reference implementation: `felixr/magic-kernel-sharp` (MIT),
  https://github.com/felixr/magic-kernel-sharp

The upstream notice states that PULSE contains an independent PyTorch
implementation of the integer-scale MKS2013 phase kernels and is not a copy of
the reference C implementation. The model artifact bundled here is the FP32
ONNX export and has SHA-256:

`66c8905a7671901623a1f74333a259c39e4b6238069b1fc2c64036672d8421fc`

The original PULSE MIT license is provided in [`LICENSE`](./LICENSE).
