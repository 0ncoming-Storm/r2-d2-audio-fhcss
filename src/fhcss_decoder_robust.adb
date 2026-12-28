with Fhcss_Dsp_Robust;
with Fhcss_Framing;
with Fhcss_Tables_Robust;

package body Fhcss_Decoder_Robust with SPARK_Mode is
   use Fhcss_Dsp_Robust;
   use Fhcss_Framing;
   use Fhcss_Lfsr;
   use Fhcss_Tables_Robust;

   procedure Drop_Prefix (State : in out Decoder_State)
     with Pre => State.Pos <= State.Len,
          Post => State.Pos = 0
                  and State.Len = State.Len'Old - State.Pos'Old
                  and State.Len <= State.Len'Old
                  and State.Snr_Sum = State.Snr_Sum'Old
                  and State.Snr_Count = State.Snr_Count'Old
   is
      N         : constant Natural := State.Pos;
      Remaining : constant Natural := State.Len - State.Pos;
   begin
      for I in 0 .. Remaining - 1 loop
         State.Buf (I) := State.Buf (N + I);
      end loop;
      State.Len := Remaining;
      State.Pos := 0;
   end Drop_Prefix;

   procedure Step (State       : in out Decoder_State;
                   Events      : in out Event_Array;
                   Event_Count : in out Natural;
                   Progress    : out Boolean)
     with Pre => State.Pos <= State.Len
                 and State.Len <= Buffer_Capacity
                 and Event_Count <= Max_Events
                 and State.Snr_Sum >= 0.0
                 and State.Snr_Sum <= 4.01E8,
          Post => State.Len = State.Len'Old
                  and State.Pos <= State.Len
                  and Event_Count >= Event_Count'Old
                  and Event_Count <= Max_Events
                  and State.Snr_Sum >= 0.0
                  and State.Snr_Sum <= 4.01E8
                  and (if not Progress then
                          State.Len - State.Pos <= Pending_Max)
   is
      M          : Float;
      Ok         : Boolean;
      Ch         : Channel_Index;
      Nib        : Nibble;
      Ratio      : Float;
      Refined    : Natural := State.Pos;
      P_Length   : Payload_Length;
      Valid      : Boolean;
      P_Len      : Natural;
      Corr_Count : Natural;
      P_Buf      : Byte_Array (0 .. Max_Payload - 1);
      Target     : Payload_Symbol_Count;
      Avg        : Float;
      Passes     : Natural := 0;
      Needed     : constant Natural := (3 * Preamble_Symbols) / 4;
   begin
      Progress := False;
      case State.Mode is
         when Searching =>
            if State.Pos + Profile_Samples > State.Len then
               return;
            end if;
            M := Corr_Metric (State.Buf, State.Pos, False);
            if M > Threshold_Acquire then
               if State.Pos + Sync_Span > State.Len then
                  return;
               end if;
               Ok := True;
               Passes := 1;
               for K in 1 .. Preamble_Symbols - 1 loop
                  pragma Loop_Invariant
                    (Passes >= 1 and Passes <= K + 1);
                  if Corr_Metric (State.Buf,
                                  State.Pos + K * Profile_Samples,
                                  False) > Threshold_Verify
                  then
                     Passes := Passes + 1;
                  end if;
               end loop;
               if Passes < Needed then
                  Ok := False;
               end if;
               if Ok then
                  Refined := Refine_Sync (State.Buf, State.Pos);
                  for K in 0 .. Sfd_Symbols - 1 loop
                     if Corr_Metric
                       (State.Buf,
                        Refined + (Preamble_Symbols + K) * Profile_Samples,
                        True) <= Threshold_Verify
                     then
                        Ok := False;
                        exit;
                     end if;
                  end loop;
               end if;
               if Ok then
                  State.Pos := Refined + Sync_Symbols * Profile_Samples;
                  State.Mode := Receiving_Header;
                  State.Hdr_Index := 0;
                  State.Pay_Index := 0;
                  State.Hop := Reset (State.Seed);
                  State.Snr_Sum := 0.0;
                  State.Snr_Count := 0;
                  if Event_Count < Max_Events then
                     Event_Count := Event_Count + 1;
                     Events (Event_Count).Kind := Status_Event;
                     Events (Event_Count).Status := Status_Locked;
                  end if;
                  Progress := True;
               else
                  State.Pos := State.Pos + 4;
                  Progress := True;
               end if;
            else
               State.Pos := State.Pos + 4;
               Progress := True;
            end if;

         when Receiving_Header =>
            if State.Pos + Profile_Samples > State.Len then
               return;
            end if;
            Demodulate (State.Buf, State.Pos, 0, Nib, Ratio);
            State.Hdr (State.Hdr_Index) := Nib;
            State.Pos := State.Pos + Profile_Samples;
            if State.Snr_Count < Max_Payload_Symbols + Header_Wire_Symbols then
               State.Snr_Count := State.Snr_Count + 1;
               if State.Snr_Sum <= 4.0E8 then
                  State.Snr_Sum := State.Snr_Sum + Ratio;
               end if;
            end if;
            if State.Hdr_Index = Header_Wire_Symbols - 1 then
               Decode_Header (State.Hdr (0 .. Header_Wire_Symbols - 1),
                              P_Length, Valid);
               if Valid then
                  State.Pay_Length := P_Length;
                  State.Pay_Index := 0;
                  State.Mode := Receiving_Payload;
               else
                  State.Mode := Searching;
                  State.Snr_Sum := 0.0;
                  State.Snr_Count := 0;
                  if Event_Count < Max_Events then
                     Event_Count := Event_Count + 1;
                     Events (Event_Count).Kind := Status_Event;
                     Events (Event_Count).Status := Status_Header_Error;
                  end if;
               end if;
               State.Hdr_Index := 0;
            else
               State.Hdr_Index := State.Hdr_Index + 1;
            end if;
            Progress := True;

         when Receiving_Payload =>
            if State.Pos + Profile_Samples > State.Len then
               return;
            end if;
            Next (State.Hop, Ch);
            Demodulate (State.Buf, State.Pos, Ch, Nib, Ratio);
            State.Pay_Nibs (State.Pay_Index) := Nib;
            State.Pay_Erase (State.Pay_Index) := Ratio < Erasure_Threshold;
            State.Pos := State.Pos + Profile_Samples;
            if State.Snr_Count < Max_Payload_Symbols + Header_Wire_Symbols then
               State.Snr_Count := State.Snr_Count + 1;
               if State.Snr_Sum <= 4.0E8 then
                  State.Snr_Sum := State.Snr_Sum + Ratio;
               end if;
            end if;
            Target := Payload_Symbols_For (State.Pay_Length);
            if State.Pay_Index = Natural (Target) - 1 then
               Decode_Payload
                 (Symbols => State.Pay_Nibs (0 .. State.Pay_Index),
                  Erasures => State.Pay_Erase (0 .. State.Pay_Index),
                  Length => State.Pay_Length,
                  Payload => P_Buf,
                  Payload_Len => P_Len,
                  Corrected => Corr_Count,
                  Valid => Valid);
               if Valid then
                  if Event_Count < Max_Events then
                     Event_Count := Event_Count + 1;
                     Events (Event_Count).Kind := Rx_Payload;
                     Events (Event_Count).Status := Status_Locked;
                     if State.Snr_Count > 0 then
                        Avg := State.Snr_Sum / Float (State.Snr_Count);
                     else
                        Avg := 0.0;
                     end if;
                     Events (Event_Count).Payload := P_Buf;
                     Events (Event_Count).Payload_Len := P_Len;
                     Events (Event_Count).Snr_Ratio := Avg;
                     Events (Event_Count).Corrected :=
                       Corr_Count mod (RS_Parity + 1);
                  end if;
               else
                  if Event_Count < Max_Events then
                     Event_Count := Event_Count + 1;
                     Events (Event_Count).Kind := Status_Event;
                     Events (Event_Count).Status := Status_Crc_Error;
                  end if;
               end if;
               State.Pay_Index := 0;
               State.Mode := Searching;
               State.Hop := Reset (State.Seed);
               State.Snr_Sum := 0.0;
               State.Snr_Count := 0;
            else
               if State.Pay_Index = Max_Payload_Symbols then
                  State.Pay_Index := 0;
               else
                  State.Pay_Index := State.Pay_Index + 1;
               end if;
            end if;
            Progress := True;
      end case;
   end Step;

   procedure Init (State : out Decoder_State; Seed : Word16) is
   begin
      State := (Buf => (others => 0.0),
                Len => 0,
                Pos => 0,
                Mode => Searching,
                Seed => Seed,
                Hop => Reset (Seed),
                Hdr_Index => 0,
                Pay_Index => 0,
                Pay_Length => 0,
                Hdr => (others => 0),
                Pay_Nibs => (others => 0),
                Pay_Erase => (others => False),
                Snr_Sum => 0.0,
                Snr_Count => 0);
   end Init;

   procedure Feed (State       : in out Decoder_State;
                   Samples     : Sample_Array;
                   Events      : out Event_Array;
                   Event_Count : out Natural) is
      Progress  : Boolean;
      Fixed_Len : Natural;
      Count     : Natural := 0;
      Base      : Natural;
   begin
      Events := (others => (Kind => Status_Event,
                            Status => Status_Locked,
                            Payload => (others => 0),
                            Payload_Len => 0,
                            Snr_Ratio => 0.0,
                            Corrected => 0));
      Drop_Prefix (State);
      Base := State.Len;
      for I in Samples'Range loop
         State.Buf (Base + I) := Samples (I);
      end loop;
      State.Len := Base + Samples'Length;
      Fixed_Len := State.Len;
      loop
         pragma Loop_Invariant
           (State.Len = Fixed_Len
            and State.Pos <= State.Len
            and Count <= Max_Events
            and Fixed_Len <= Buffer_Capacity
            and State.Snr_Sum >= 0.0
            and State.Snr_Sum <= 4.01E8);
         Step (State, Events, Count, Progress);
         exit when not Progress;
      end loop;
      Drop_Prefix (State);
      Event_Count := Count;
   end Feed;
end Fhcss_Decoder_Robust;
