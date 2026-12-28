package body Fhcss_GF with SPARK_Mode is
   function Mul (A, B : Byte) return Byte is
      X   : Byte := A;
      Y   : Byte := B;
      Res : Byte := 0;
   begin
      if A = 0 or else B = 0 then
         return 0;
      end if;
      for I in 0 .. 7 loop
         if (Y and 1) /= 0 then
            Res := Res xor X;
         end if;
         if (X and 16#80#) /= 0 then
            X := (X * 2) xor 16#1D#;
         else
            X := X * 2;
         end if;
         Y := Y / 2;
      end loop;
      return Res;
   end Mul;

   function Pow (Base : Byte; Exp : Natural) return Byte
     with Post => (if Exp = 0 then Pow'Result = 1)
   is
      Result : Byte := 1;
      B      : Byte := Base;
      E      : Natural := Exp;
   begin
      while E > 0 loop
         pragma Loop_Invariant (E <= Exp);
         pragma Loop_Variant (Decreases => E);
         if E mod 2 = 1 then
            Result := Mul (Result, B);
         end if;
         B := Mul (B, B);
         E := E / 2;
      end loop;
      return Result;
   end Pow;

   function Inv (A : Byte) return Byte is
   begin
      if A = 0 then
         return 0;
      end if;
      return Pow (A, 254);
   end Inv;

   function Alpha (E : Integer) return Byte is
   begin
      return Pow (2, E mod 255);
   end Alpha;
end Fhcss_GF;
