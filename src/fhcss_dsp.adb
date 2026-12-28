with Fhcss_Framing;
with Fhcss_Tables;

package body Fhcss_Dsp with SPARK_Mode is
   use Fhcss_Tables;

   function C_Sin (X : Float) return Unit_Float is
      R : constant Long_Float := C_Sin_D (Long_Float (X));
   begin
      return Unit_Float (R);
   end C_Sin;

   function C_Cos (X : Float) return Unit_Float is
      R : constant Long_Float := C_Cos_D (Long_Float (X));
   begin
      return Unit_Float (R);
   end C_Cos;

   function Reduce_Angle (Cycles : Float) return Float is
      K      : Integer;
      Frac   : Float;
      Result : Float;
   begin
      pragma Assert (Cycles >= 0.0 and Cycles <= 500.0);
      K := Integer (Cycles);
      pragma Assert (K >= 0 and K <= 500);
      Frac := Cycles - Float (K);
      pragma Assert (Frac >= -600.0 and Frac <= 600.0);
      Result := Two_Pi * Frac;
      pragma Assert (Result >= -5000.0 and Result <= 5000.0);
      return Result;
   end Reduce_Angle;

   procedure Synthesize_Symbol (C      : Channel_Index;
                                S      : Symbol_Value;
                                Down   : Boolean;
                                Buf    : in out Sample_Array;
                                Offset : Natural) is
      Fb : constant Float :=
        Float (Base_Frequency) + Float (Bandwidth) * Float (C);
      Fs : constant Float :=
        Float (Bandwidth / Symbol_Alphabet) * Float (S);
      Tw : constant Float :=
        0.016 * (1.0 - Float (S) / Float (Symbol_Alphabet));
      B  : constant Float := Float (Bandwidth);
      Mu : constant Float :=
        Float (Bandwidth * Sample_Rate) / Float (Symbol_Samples);
      T      : Float;
      Cycles : Float;
      Angle  : Float;
   begin
      for N in 0 .. Symbol_Samples - 1 loop
         T := Float (N) / Float (Sample_Rate);
         if Down then
            Cycles := Fb * T + B * T - 0.5 * Mu * T * T;
         else
            Cycles := Fb * T + Fs * T + 0.5 * Mu * T * T;
            if T > Tw then
               Cycles := Cycles - B * (T - Tw);
            end if;
         end if;
         pragma Assert (Cycles >= 0.0 and Cycles <= 500.0);
         Angle := Reduce_Angle (Cycles);
         Buf (Offset + N) :=
           Signal_Amplitude * Window (N) * C_Cos (Angle);
      end loop;
   end Synthesize_Symbol;

   procedure Synthesize_Frame (Frame : Frame_Plan;
                               Count : Frame_Count;
                               Buf   : in out Sample_Array) is
   begin
      for K in 0 .. Count - 1 loop
         Synthesize_Symbol (Frame (K).Channel, Frame (K).Value,
                            Frame (K).Down, Buf, K * Symbol_Samples);
      end loop;
   end Synthesize_Frame;

   function Corr_Metric (X        : Sample_Array;
                         Start    : Natural;
                         Template : Complex_Table) return Float is
      Re     : Float := 0.0;
      Im     : Float := 0.0;
      Energy : Float := 0.0;
      V      : Float;
      Denom  : Float;
   begin
      for N in 0 .. Symbol_Samples - 1 loop
         Re := Re + X (Start + N) * Template (N).Re;
         Im := Im + X (Start + N) * Template (N).Im;
         V := X (Start + N) * Window (N);
         Energy := Energy + V * V;
      end loop;
      Denom := Energy * Template_Energy;
      if Energy <= 1.0E-12 or Denom <= 1.0E-20 then
         return 0.0;
      end if;
      return (Re * Re + Im * Im) / Denom;
   end Corr_Metric;

   procedure Demodulate (X           : Sample_Array;
                         Start       : Natural;
                         C           : Channel_Index;
                         Data_Nibble : out Nibble;
                         Snr_Ratio   : out Float) is
      Z          : Complex_Table;
      Xr, Xi     : Float;
      Cre, Cim   : Float;
      Zre, Zim   : Float;
      Idx        : Natural;
      Jm         : Natural;
      J          : Integer;
      Power      : Float;
      Total      : Float := 0.0;
      Best_Power : Float := -1.0;
      Ratio      : Float;
      Best_Bin   : Natural range 0 .. 31 := 0;
      Half       : Integer;
      S_Nib      : Nibble := 0;
   begin
      for N in 0 .. Symbol_Samples - 1 loop
         Idx := (Natural (C) * N * 32) mod Symbol_Samples;
         Cre := Trig_Cos (Idx);
         Cim := -Trig_Sin (Idx);
         Xr := X (Start + N) * Up_Template (N).Re;
         Xi := X (Start + N) * Up_Template (N).Im;
         Z (N).Re := Xr * Cre - Xi * Cim;
         Z (N).Im := Xr * Cim + Xi * Cre;
      end loop;

      for K in 0 .. 31 loop
         J := K - 16;
         if J >= 0 then
            Jm := J;
         else
            Jm := J + Symbol_Samples;
         end if;
         Zre := 0.0;
         Zim := 0.0;
         for N in 0 .. Symbol_Samples - 1 loop
            Idx := (Jm * N) mod Symbol_Samples;
            Cre := Trig_Cos (Idx);
            Cim := -Trig_Sin (Idx);
            Zre := Zre + Z (N).Re * Cre - Z (N).Im * Cim;
            Zim := Zim + Z (N).Re * Cim + Z (N).Im * Cre;
         end loop;
         Power := Zre * Zre + Zim * Zim;
         Total := Total + Power;
         if Power > Best_Power then
            Best_Power := Power;
            Best_Bin := K;
         end if;
      end loop;

      if Total - Best_Power > 1.0E-9 then
         Ratio := Best_Power / (Total - Best_Power);
      else
         Ratio := 1.0E6;
      end if;
      if Ratio > 1.0E6 then
         Ratio := 1.0E6;
      end if;
      if Ratio < 0.0 then
         Ratio := 0.0;
      end if;
      Snr_Ratio := Ratio;

      J := Integer (Best_Bin) - 16;
      if J >= 0 then
         Half := J / 2;
      else
         Half := -(((-J) + 1) / 2);
      end if;
      if Half < 0 then
         S_Nib := Nibble (Half + 16);
      else
         S_Nib := Nibble (Half);
      end if;
      Data_Nibble := Fhcss_Framing.Gray_Inverse (S_Nib);
   end Demodulate;

   function Refine_Sync (X     : Sample_Array;
                         Start : Natural) return Natural is
      Best_Pos   : Natural := Start;
      Best_Score : Float := -1.0;
      Sum        : Float;
      P          : Integer;
   begin
      for D in -24 .. 24 loop
         pragma Loop_Invariant
           (Best_Pos <= Start + 24
            and (if Start >= 24 then Best_Pos >= Start - 24
                 else Best_Pos >= 0));
         P := Integer (Start) + D;
         if P >= 0
           and then P + 6 * Symbol_Samples <= Integer (X'Length)
         then
            Sum := 0.0;
            for K in 0 .. 5 loop
               Sum := Sum + Corr_Metric
                 (X, Natural (P + K * Symbol_Samples), Up_Template);
            end loop;
            if Sum > Best_Score then
               Best_Score := Sum;
               Best_Pos := Natural (P);
            end if;
         end if;
      end loop;
      return Best_Pos;
   end Refine_Sync;
end Fhcss_Dsp;
