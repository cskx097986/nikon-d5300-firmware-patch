// Apply the names and comments in a symbols CSV to the current program.
// args: CSV       lines: kind,address,name,comment     kind = func | thumb | arm | data
//   func         name an existing function (created if missing)
//   thumb / arm  force disassembly in that mode first: for code that auto-analysis misses
//   data         label plus end-of-line comment
// @category Nikon
import ghidra.app.script.GhidraScript;
import ghidra.app.cmd.disassemble.ArmDisassembleCommand;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.SourceType;
import java.nio.file.*;

public class ApplySymbols extends GhidraScript {
  public void run() throws Exception {
    String path = getScriptArgs().length > 0 ? getScriptArgs()[0] : askFile("Symbols CSV", "Apply").getPath();
    int done = 0, failed = 0;
    for (String line : Files.readAllLines(Paths.get(path))) {
      line = line.trim();
      if (line.isEmpty() || line.startsWith("#") || line.startsWith("kind,")) continue;
      String[] f = line.split(",", 4);
      Address ad = toAddr(Long.decode(f[1]));
      String name = f[2], note = f.length > 3 ? f[3].trim() : "";
      try {
        if (f[0].equals("data")) {
          createLabel(ad, name, true, SourceType.USER_DEFINED);
          if (!note.isEmpty()) setEOLComment(ad, note);
        } else {
          Function fn = getFunctionAt(ad);
          if (fn == null && !f[0].equals("func")) {
            clearListing(ad, ad.add(3));
            new ArmDisassembleCommand(ad, null, f[0].equals("thumb")).applyTo(currentProgram, monitor);
          }
          if (fn == null) fn = createFunction(ad, name);
          if (fn == null) throw new Exception("no function (inside " + getFunctionContaining(ad) + ")");
          fn.setName(name, SourceType.USER_DEFINED);
          if (!note.isEmpty()) fn.setComment(note);
        }
        done++;
      } catch (Exception e) { failed++; println("SYMBOL FAILED " + line + ": " + e.getMessage()); }
    }
    println("SYMBOLS applied " + done + ", failed " + failed);
  }
}
