package thesis.rap.app;

import thesis.rap.analysis.FileFingerprint;
import thesis.rap.image.CanonicalReferenceJpeg;
import thesis.rap.image.GeometrySelection;
import thesis.rap.image.SamplingGeometry;
import thesis.rap.image.SourceImageContext;
import thesis.rap.image.UnencodableReferenceException;
import thesis.rap.jni.JpegComponent;
import thesis.rap.jni.JpegImage;

import java.io.BufferedOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Locale;

/**
 * Detection-study support: writes the canonical reference JPEG that the embedder
 * would use as its cover at one fixed QF and geometry, and optionally the
 * unrounded DCT coefficients (in quantization-bin units) for side-informed
 * baselines.
 *
 * <p>The cover is produced by {@link CanonicalReferenceJpeg#build}, the same
 * routine the embedder calls, so a RAP-UNIWARD stego written at the same QF and
 * geometry differs from this file only in its modified coefficients.
 */
public final class ReferenceExport {
    /** Exit status used when the reference cannot be encoded at the QF. */
    public static final int UNENCODABLE_EXIT = 3;

    private ReferenceExport() {}

    public static int run(
            Path png, Path out, int qf, String geometryMode, Path precoverDir
    ) throws Exception {
        if (qf < 1 || qf > 100) {
            throw new IllegalArgumentException("--qf must be in 1..100");
        }
        GeometrySelection selection = GeometrySelection.parse(geometryMode);
        if (selection.isMultiple()) {
            throw new IllegalArgumentException(
                    "export-reference needs exactly one geometry, not " + geometryMode);
        }
        SamplingGeometry geometry = selection.geometries().get(0);
        SourceImageContext source = SourceImageContext.load(png);
        if (out.getParent() != null) Files.createDirectories(out.getParent());
        JpegImage written;
        try {
            written = CanonicalReferenceJpeg.build(source, out, qf, geometry);
        } catch (UnencodableReferenceException e) {
            Files.deleteIfExists(out);
            System.err.println("UNENCODABLE_REFERENCE " + e.getMessage());
            return UNENCODABLE_EXIT;
        }
        StringBuilder json = new StringBuilder();
        json.append("{\n");
        json.append("  \"png\": \"").append(escape(png.toString())).append("\",\n");
        json.append("  \"png_sha256\": \"").append(FileFingerprint.sha256(png)).append("\",\n");
        json.append("  \"cover\": \"").append(escape(out.toString())).append("\",\n");
        json.append("  \"cover_sha256\": \"").append(FileFingerprint.sha256(out)).append("\",\n");
        json.append("  \"qf\": ").append(qf).append(",\n");
        json.append("  \"geometry\": \"").append(geometry.label()).append("\",\n");
        json.append("  \"width\": ").append(written.width).append(",\n");
        json.append("  \"height\": ").append(written.height).append(",\n");
        json.append("  \"components\": [\n");
        for (int c = 0; c < written.components.length; c++) {
            JpegComponent comp = written.component(c);
            json.append(String.format(Locale.ROOT,
                    "    {\"index\": %d, \"width_blocks\": %d, \"height_blocks\": %d, "
                            + "\"h_sampling\": %d, \"v_sampling\": %d}%s%n",
                    c, comp.widthBlocks, comp.heightBlocks,
                    comp.hSamplingFactor, comp.vSamplingFactor,
                    c + 1 < written.components.length ? "," : ""));
        }
        json.append("  ]");
        if (precoverDir != null) {
            Files.createDirectories(precoverDir);
            String stem = stem(out);
            json.append(",\n  \"precover\": [\n");
            for (int c = 0; c < written.components.length; c++) {
                JpegComponent comp = written.component(c);
                double[] raw = source.rawDctCoefficients(written, c);
                double[] binUnits = new double[raw.length];
                for (int i = 0; i < raw.length; i++) {
                    int k = i % 64;
                    binUnits[i] = raw[i] / Math.max(1, comp.quantTable[k]);
                }
                Path npy = precoverDir.resolve(stem + "_precover_c" + c + ".npy");
                writeNpy(npy, binUnits, comp.heightBlocks, comp.widthBlocks);
                json.append("    \"").append(escape(npy.toString())).append("\"")
                        .append(c + 1 < written.components.length ? ",\n" : "\n");
            }
            json.append("  ]");
        }
        json.append("\n}\n");
        Path sidecar = out.resolveSibling(stem(out) + ".reference.json");
        Files.writeString(sidecar, json.toString(), StandardCharsets.UTF_8);
        System.out.println("REFERENCE_WRITTEN " + out + " qf=" + qf + " geometry=" + geometry.label());
        return 0;
    }

    /** Writes a little-endian float64 NumPy .npy array of shape (h, w, 64). */
    static void writeNpy(Path path, double[] data, int heightBlocks, int widthBlocks)
            throws IOException {
        if ((long) heightBlocks * widthBlocks * 64 != data.length) {
            throw new IllegalArgumentException("shape does not match data length");
        }
        String dict = "{'descr': '<f8', 'fortran_order': False, 'shape': ("
                + heightBlocks + ", " + widthBlocks + ", 64), }";
        int preamble = 10; // magic(6) + version(2) + header length(2)
        int total = preamble + dict.length() + 1;
        int pad = (64 - (total % 64)) % 64;
        StringBuilder header = new StringBuilder(dict);
        header.append(" ".repeat(pad)).append('\n');
        byte[] headerBytes = header.toString().getBytes(StandardCharsets.US_ASCII);
        try (OutputStream os = new BufferedOutputStream(Files.newOutputStream(path), 1 << 16)) {
            os.write(new byte[]{(byte) 0x93, 'N', 'U', 'M', 'P', 'Y', 1, 0});
            os.write(headerBytes.length & 0xff);
            os.write((headerBytes.length >>> 8) & 0xff);
            os.write(headerBytes);
            ByteBuffer buf = ByteBuffer.allocate(8 * 4096).order(ByteOrder.LITTLE_ENDIAN);
            for (double v : data) {
                if (!buf.hasRemaining()) {
                    os.write(buf.array(), 0, buf.position());
                    buf.clear();
                }
                buf.putDouble(v);
            }
            os.write(buf.array(), 0, buf.position());
        }
    }

    private static String stem(Path out) {
        String name = out.getFileName().toString();
        int dot = name.lastIndexOf('.');
        return dot > 0 ? name.substring(0, dot) : name;
    }

    private static String escape(String s) {
        return s.replace("\\", "\\\\").replace("\"", "\\\"");
    }
}
