using System;

namespace TrayKit.Core;

/// <summary>
/// A single PNG-encoded frame to embed in a Windows ICO container.
/// </summary>
/// <param name="Size">Square icon dimension in pixels, from 1 through 256.</param>
/// <param name="PngBytes">Raw PNG image payload bytes for this frame.</param>
public sealed record IcoFrame(int Size, ReadOnlyMemory<byte> PngBytes);
