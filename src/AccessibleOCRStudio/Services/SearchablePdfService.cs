using System.Diagnostics;
namespace AccessibleOCRStudio.Services;

public sealed class SearchablePdfService
{
    public async Task CreateAsync(string input, string output, AppSettings settings, IProgress<string>? progress = null, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var baseDir = AppContext.BaseDirectory;
        var paddle = new OcrBackendService();
        var ext = Path.GetExtension(input).ToLowerInvariant();
        var temp = Path.Combine(Path.GetTempPath(), "AccessibleOCRStudio", "pdf-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(temp);
        try
        {
            var images = new List<string>();
            if (ext == ".pdf")
            {
                var render = File.Exists(Path.Combine(baseDir,"pdf","pdftoppm.exe")) ? Path.Combine(baseDir,"pdf","pdftoppm.exe") : "pdftoppm";
                await Run(render, new[]{"-r","300","-png",input,Path.Combine(temp,"page")}, cancellationToken);
                images.AddRange(Directory.GetFiles(temp,"page-*.png").OrderBy(PageNumber));
            }
            else images.Add(input);
            if (images.Count == 0) throw new InvalidOperationException("No pages were available for searchable PDF creation.");
            var pdfs = new List<string>();
            for (var i=0;i<images.Count;i++)
            {
                cancellationToken.ThrowIfCancellationRequested();
                progress?.Report(UiLanguage.T("Creating searchable PDF page {0} of {1}.")
                    .Replace("{0}", (i + 1).ToString()).Replace("{1}", images.Count.ToString()));
                var stem=Path.Combine(temp,$"ocr-{i+1:0000}");
                var prepared = await new ImagePreprocessingService().PrepareAsync(images[i], settings, cancellationToken);
                try
                {
                    var recognized = await paddle.RecognizeAsync(prepared.Path, settings, cancellationToken);
                    cancellationToken.ThrowIfCancellationRequested();
                    await paddle.CreatePdfPageAsync(prepared.Path, stem + ".pdf", recognized, cancellationToken);
                    pdfs.Add(stem+".pdf");
                }
                finally { if (prepared.Temporary) File.Delete(prepared.Path); }
            }
            var result = pdfs[0];
            if (pdfs.Count > 1)
            {
                var merge = File.Exists(Path.Combine(baseDir,"pdf","pdfunite.exe")) ? Path.Combine(baseDir,"pdf","pdfunite.exe") : "pdfunite";
                result = Path.Combine(temp, "merged.pdf");
                await Run(merge, pdfs.Concat(new[] { result }), cancellationToken);
            }
            await CommitAsync(result, output, cancellationToken);
        }
        finally { try { Directory.Delete(temp, true); } catch { } }
    }

    // Stage in the destination directory so the final rename is on one volume.
    internal static async Task CommitAsync(string result, string output, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var fullOutput = Path.GetFullPath(output);
        var stage = Path.Combine(Path.GetDirectoryName(fullOutput)!, $".TextBridge-{Guid.NewGuid():N}.tmp");
        try
        {
            await using (var input = File.OpenRead(result))
            await using (var file = new FileStream(stage, FileMode.CreateNew, FileAccess.Write, FileShare.None, 81920, true))
            {
                await input.CopyToAsync(file, cancellationToken);
                await file.FlushAsync(cancellationToken);
            }
            cancellationToken.ThrowIfCancellationRequested();
            File.Move(stage, fullOutput, overwrite: true);
        }
        finally { try { File.Delete(stage); } catch { } }
    }

    internal static int PageNumber(string path)
    {
        var name = Path.GetFileNameWithoutExtension(path);
        return int.TryParse(name[(name.LastIndexOf('-') + 1)..], out var page) ? page : int.MaxValue;
    }
    private static async Task Run(string exe, IEnumerable<string> args, CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var psi = new ProcessStartInfo(exe) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true };
        foreach (var arg in args) psi.ArgumentList.Add(arg);
        using var process = Process.Start(psi) ?? throw new InvalidOperationException($"Could not start {exe}.");
        using var stop = cancellationToken.Register(() => { try { if (!process.HasExited) process.Kill(entireProcessTree: true); } catch { } });
        // Drain stderr while the process runs, then wait for exit before deleting scratch files.
        var stderr = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        var error = await stderr;
        cancellationToken.ThrowIfCancellationRequested();
        if (process.ExitCode != 0) throw new InvalidOperationException($"{exe} failed. {error}".Trim());
    }
}
