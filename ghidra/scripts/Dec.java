// Decompile functions or list references. Run through ghidra/gq.
// args: OUT [d|t|a|r]:ADDR ...
//   d = decompile the function containing ADDR    r = list references to ADDR
//   t / a = first force Thumb / ARM disassembly at ADDR and create a function there, then decompile.
//           Use t when Ghidra has no function: auto-analysis misses some Thumb code in this firmware.
// @category Nikon
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.*;
import java.io.*;
public class Dec extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs();
    PrintWriter out = new PrintWriter(new FileWriter(a[0]));
    DecompInterface di = new DecompInterface(); di.openProgram(currentProgram);
    for (int i = 1; i < a.length; i++) {
      String[] p = a[i].split(":"); Address ad = toAddr(Long.parseLong(p[1].replace("0x",""),16));
      if (p[0].equals("d") || p[0].equals("t") || p[0].equals("a")) {
        Function f = getFunctionContaining(ad);
        if (f == null || p[0].equals("t") || p[0].equals("a")) { clearListing(ad, ad.add(Integer.parseInt(p.length>2?p[2]:"4096"))); new ghidra.app.cmd.disassemble.ArmDisassembleCommand(ad, null, !p[0].equals("a")).applyTo(currentProgram, monitor); if (getFunctionAt(ad)!=null) removeFunction(getFunctionAt(ad)); createFunction(ad, null); f = getFunctionAt(ad); }
        if (f == null) { out.println("// no function at " + ad); continue; }
        DecompileResults r = di.decompileFunction(f, 60, monitor);
        out.println("// ===== " + f.getName() + " @ " + f.getEntryPoint());
        out.println(r.getDecompiledFunction() != null ? r.getDecompiledFunction().getC() : "// fail " + r.getErrorMessage());
      } else if (p[0].equals("r")) {
        out.println("// refs to " + ad);
        for (Reference r : getReferencesTo(ad)) {
          Function f = getFunctionContaining(r.getFromAddress());
          out.println(r.getFromAddress() + " " + r.getReferenceType() + " in " + (f == null ? "?" : f.getName() + "@" + f.getEntryPoint()));
        }
      }
    }
    out.close();
  }
}
